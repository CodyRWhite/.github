"""Checks that the text of a pull request or an issue follows the templates of its repository.

    python3 -I template_check pull-request     fails if the description isn't filled in
    python3 -I template_check issue            keeps the label `needs info` on an issue that isn't filled in
    python3 -I template_check stale            closes the issues that got no answer
    python3 -I template_check validate FOLDER  checks the templates of a checkout themselves

The first three read GITHUB_REPOSITORY, GITHUB_TOKEN and, for the number, GITHUB_EVENT_PATH or --number. The number is all that
is taken from the event: the text always comes fresh from GitHub, so that a rerun judges what is there now.

Ends with 0 (fine), 1 (not filled in, or a broken template in `validate`) or 2 (the check itself could not do its work).
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

import messages
import templates
from github import GitHub, GitHubError

LABEL = "needs info"
OWN_ACCOUNT = "github-actions[bot]"     # the account of the workflow's token; people can't have a name with brackets
TEMPLATE = ".github/pull_request_template.md"
FORMS = ".github/ISSUE_TEMPLATE"
NOT_FILLED_IN, FAILED = 1, 2


def say(text):
    """Prints without letting a text act as a command to the runner, which reads ::command:: and ##[command] from the output."""
    for line in str(text).splitlines():
        safe = line.replace("::", ": :").replace("##[", "## [")
        print("".join(c if c.isprintable() else " " for c in safe).encode("ascii", "backslashreplace").decode(), flush=True)


def annotate(level, text):
    text = " ".join(text.split()).replace("%", "%25").replace("::", ": :")
    print(f"::{level} title=Template::{text}", flush=True)


def summarize(text):
    """Shows the text on the page of the run, which is all that a pull request from a fork gets."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as file:
            file.write(text + "\n")


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def moment(text):
    """A time as GitHub and the hidden line write it, or None."""
    try:
        return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return None


class Check:
    def __init__(self, github, repository, server, exempt, days):
        self.github, self.repository, self.exempt, self.days = github, repository, exempt, days
        self.link = f"{server.rstrip('/')}/{repository}"
        self.new_issue = f"{self.link}/issues/new/choose"
        self._forms = None

    # Who wrote it

    def is_exempt(self, thing):
        user = thing.get("user") or {}
        return user.get("type") == "Bot" and str(user.get("login")).lower() in self.exempt

    @staticmethod
    def is_own(user):
        return bool(user) and user.get("type") == "Bot" and user.get("login") == OWN_ACCOUNT

    @staticmethod
    def text_of(thing):
        if "body" not in thing or not (thing["body"] is None or isinstance(thing["body"], str)):
            raise GitHubError("the answer from GitHub has no text")
        return thing["body"] or ""

    # The one comment

    def own_comment(self, comments):
        """(comment, state): the first comment that the check itself wrote. The hidden line alone proves nothing, anybody can type it."""
        own = [(c, s) for c in comments if self.is_own(c.get("user")) and (s := messages.read_state(c.get("body"))) is not None]
        for extra, _ in own[1:]:
            self.github.send("DELETE", f"/issues/comments/{extra['id']}")
        return own[0] if own else (None, {})

    def keep_comment(self, number, comment, state, text):
        body = messages.with_state(state, text)
        if comment is None:
            self.github.send("POST", f"/issues/{number}/comments", {"body": body})
        elif comment["body"].replace("\r\n", "\n") != body:
            self.github.send("PATCH", f"/issues/comments/{comment['id']}", {"body": body})

    # Pull requests

    def pull_request(self, number, template_path):
        pull = self.github.one(f"/pulls/{number}")
        if self.is_exempt(pull):
            say(f"Pull request {number} is from {pull['user']['login']}, which is exempt.")
            return 0
        text = self.text_of(pull)
        branch = self.github.default_branch()
        try:
            template_text = self.github.file(template_path, branch)
        except GitHubError as error:
            if error.status == 404:
                raise templates.TemplateError(f"{template_path} isn't on the default branch, so there is nothing to compare with") from None
            raise
        problems = templates.judge_pull_request(text, templates.read_pull_request_template(template_text))
        self.report(f"Pull request {number}", problems)
        link = f"{self.link}/blob/{urllib.parse.quote(branch)}/{urllib.parse.quote(template_path)}"
        if problems:
            summarize(messages.pull_request_open(problems, link))
        if pull.get("state") == "open":
            try:
                comment, _ = self.own_comment(self.github.all(f"/issues/{number}/comments"))
                if problems:
                    self.keep_comment(number, comment, {"state": "incomplete"}, messages.pull_request_open(problems, link))
                elif comment:
                    self.keep_comment(number, comment, {"state": "complete"}, messages.pull_request_done())
            except GitHubError as error:
                if error.status != 403 or not self.is_from_a_fork(pull):
                    raise
                say("No comment: GitHub gives the check no right to write on a pull request from a fork.")
        if problems:
            annotate("error", "The description isn't filled in yet. The summary of this run says what is missing.")
            return NOT_FILLED_IN
        return 0

    def is_from_a_fork(self, pull):
        """True only if GitHub names another repository. A fork that was deleted since has none."""
        source = (pull.get("head") or {}).get("repo", {})
        return source is None or bool(source.get("full_name")) and source["full_name"].lower() != self.repository.lower()

    @staticmethod
    def report(what, problems):
        say(f"{what}: {'not filled in' if problems else 'filled in'}")
        for problem in problems:
            say(f"- {problem.kind}: {problem.text}" if problem.text else f"- {problem.kind}")

    # Issues

    def forms(self):
        if self._forms is None:
            branch = self.github.default_branch()
            try:
                names = self.github.folder(FORMS, branch)
            except GitHubError as error:
                if error.status == 404:
                    raise templates.TemplateError(f"{FORMS} isn't on the default branch, so there is nothing to compare with") from None
                raise
            self._forms = templates.read_forms({name: self.github.file(f"{FORMS}/{name}", branch) for name in names})
        return self._forms

    @staticmethod
    def has_label(issue):
        return any(label["name"].lower() == LABEL for label in issue["labels"])

    def label_is_own(self, number):
        """True if the check put the label there, not a person who asks something else."""
        last = None
        for event in self.github.all(f"/issues/{number}/events"):
            if event.get("event") == "labeled" and event.get("label", {}).get("name", "").lower() == LABEL:
                last = event
        return bool(last) and self.is_own(last.get("actor"))

    def add_label(self, number):
        try:
            self.github.one(f"/labels/{urllib.parse.quote(LABEL)}")
        except GitHubError as error:
            if error.status != 404:
                raise
            try:
                self.github.send("POST", "/labels", {"name": LABEL, "color": "fbca04",
                                                     "description": "Details are missing, see the comment"})
            except GitHubError as second:
                if second.status != 422:    # 422: another run was faster
                    raise
        self.github.send("POST", f"/issues/{number}/labels", {"labels": [LABEL]})

    @staticmethod
    def digest(text, problems):
        shown = "\0".join([text, *(f"{p.kind}:{p.text}" for p in problems)])
        return hashlib.sha256(shown.encode("utf-8", "surrogatepass")).hexdigest()

    def issue(self, number):
        issue = self.github.one(f"/issues/{number}")
        if "pull_request" in issue:
            raise GitHubError(f"{number} is a pull request, not an issue")
        if self.is_exempt(issue):
            say(f"Issue {number} is from {issue['user']['login']}, which is exempt.")
            return
        text = self.text_of(issue)
        form, problems = templates.judge_issue(text, self.forms())
        self.report(f"Issue {number}", problems)
        comment, state = self.own_comment(self.github.all(f"/issues/{number}/comments"))
        self.settle(issue, text, form, problems, comment, state)

    def settle(self, issue, text, form, problems, comment, state):
        number, is_open = issue["number"], issue["state"] == "open"
        closed_here = not is_open and state.get("state") == "closed" and self.is_own(issue.get("closed_by"))
        if problems:
            if not is_open and not closed_here:
                return
            new = {"state": "incomplete" if is_open else "closed", "asked": now().strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "digest": self.digest(text, problems)}
            write = messages.issue_open if is_open else messages.issue_closed
            self.keep_comment(number, comment, new, write(form, self.forms(), problems, self.new_issue, self.days))
            if not self.has_label(issue):
                self.add_label(number)
            return
        if comment:
            self.keep_comment(number, comment, {"state": "complete"}, messages.issue_done())
        if self.has_label(issue) and self.label_is_own(number):
            self.github.send("DELETE", f"/issues/{number}/labels/{urllib.parse.quote(LABEL)}")
        if closed_here:
            self.github.send("PATCH", f"/issues/{number}", {"state": "open"})

    # Issues without an answer

    def stale(self):
        failed = 0
        for listed in self.github.all(f"/issues?state=open&labels={urllib.parse.quote(LABEL)}&sort=created&direction=asc"):
            if "pull_request" in listed:
                continue
            try:
                say(f"Issue {listed['number']}: {self.stale_issue(listed['number'])}")
            except GitHubError as error:
                failed += 1
                annotate("error", f"Issue {listed['number']}: {error}")
        return FAILED if failed else 0

    def stale_issue(self, number):
        """Closes the issue if it is time, and says what was done. In doubt it stays open."""
        comments = self.github.all(f"/issues/{number}/comments")
        comment, state = self.own_comment(comments)
        asked = moment(state.get("asked"))
        if not comment or state.get("state") != "incomplete" or not asked:
            return "left alone, the check has no open question here"
        if now() - asked < datetime.timedelta(days=self.days):
            return "still has time"
        issue = self.github.one(f"/issues/{number}")
        if issue["state"] != "open" or not self.has_label(issue) or self.is_exempt(issue):
            return "left alone, it changed just now"
        author = (issue.get("user") or {}).get("id")
        for other in comments:
            written = moment(other.get("updated_at"))
            if author is not None and (other.get("user") or {}).get("id") == author and (written is None or written >= asked):
                return "left alone, the author answered: a person has to look"
        if not self.label_is_own(number):
            return "left alone, a person set the label"
        text = self.text_of(issue)
        form, problems = templates.judge_issue(text, self.forms())
        digest = self.digest(text, problems)
        if not problems or digest != state.get("digest"):
            self.settle(issue, text, form, problems, comment, state)
            return "asked again, the text or the form changed" if problems else "is filled in now"
        closed = {"state": "closed", "asked": state["asked"], "digest": digest}
        self.keep_comment(number, comment, closed, messages.issue_closed(form, self.forms(), problems, self.new_issue, self.days))
        self.github.send("PATCH", f"/issues/{number}", {"state": "closed", "state_reason": "not_planned"})
        return "would be closed" if self.github.dry_run else "closed"


def validate(folder, template_path):
    """Checks the templates themselves, from files. Used on pull requests that change them."""
    root, problems, checked = Path(folder), [], 0

    def attempt(action):
        nonlocal checked
        checked += 1
        try:
            action()
        except templates.TemplateError as error:
            problems.append(str(error))
        except (OSError, UnicodeDecodeError) as error:
            problems.append(f"a file can't be read ({type(error).__name__})")

    if (root / template_path).is_file():
        attempt(lambda: templates.read_pull_request_template((root / template_path).read_text("utf-8")))
    forms = root / FORMS
    if forms.is_dir():
        attempt(lambda: templates.read_forms({f.name: f.read_text("utf-8") for f in forms.iterdir() if f.is_file()}))
        settings = next((f for f in (forms / "config.yml", forms / "config.yaml") if f.is_file()), None)
        if settings:
            attempt(lambda: templates.check_config(settings.read_text("utf-8"), settings.name))
        else:
            problems.append(f"{FORMS}/config.yml is missing: it turns blank issues off")
    if not checked:
        problems.append(f"there is neither {template_path} nor {FORMS}")
    for problem in problems:
        annotate("error", problem)
    if not problems:
        say("The templates are fine.")
    return NOT_FILLED_IN if problems else 0


def event_number(kind):
    path = os.environ.get("GITHUB_EVENT_PATH")
    try:
        number = json.loads(Path(path).read_text("utf-8"))[kind]["number"]
    except (TypeError, KeyError, OSError, ValueError):
        number = None
    if type(number) is not int or number < 1:
        raise GitHubError(f"the event doesn't name a {kind.replace('_', ' ')}")
    return number


def bots(text):
    names = {name.lower() for name in re.split(r"[\s,]+", text) if name}
    for name in names:
        if not re.fullmatch(r"[a-z0-9-]+\[bot\]", name):
            raise argparse.ArgumentTypeError("write bot accounts as name[bot], with commas between them")
    return names


def days(text):
    if not re.fullmatch(r"[0-9]{1,3}", text) or not 1 <= int(text) <= 365:
        raise argparse.ArgumentTypeError("a number from 1 to 365")
    return int(text)


def main(words=None):
    parser = argparse.ArgumentParser(prog="template_check", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_subparsers(dest="mode", required=True)
    for mode in ("pull-request", "issue", "stale"):
        sub = modes.add_parser(mode)
        sub.add_argument("--exempt-bots", type=bots, default={"dependabot[bot]"}, help="accounts that need no filled in text")
        sub.add_argument("--days", type=days, default=14, help="days until an issue without an answer closes")
        sub.add_argument("--dry-run", action="store_true", help="only say what would be done")
        if mode != "stale":
            sub.add_argument("--number", type=int, help="the pull request or issue, instead of the one in the event")
        if mode == "pull-request":
            sub.add_argument("--template", default=TEMPLATE, help="path of the pull request template")
    sub = modes.add_parser("validate")
    sub.add_argument("folder")
    sub.add_argument("--template", default=TEMPLATE)
    options = parser.parse_args(words)
    if options.mode == "validate":
        return validate(options.folder, options.template)
    try:
        repository = os.environ.get("GITHUB_REPOSITORY")
        github = GitHub(repository, os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_API_URL") or "https://api.github.com",
                        options.dry_run, say)
        check = Check(github, repository, os.environ.get("GITHUB_SERVER_URL") or "https://github.com", options.exempt_bots, options.days)
        if options.mode == "stale":
            return check.stale()
        kind = options.mode.replace("-", "_")
        number = event_number(kind) if options.number is None else options.number
        if options.mode == "pull-request":
            return check.pull_request(number, options.template)
        check.issue(number)
        return 0
    except templates.TemplateError as error:
        annotate("error", f"The template of this repository needs a repair: {error}")
    except GitHubError as error:
        annotate("error", f"The check could not finish: {error}. Run it again, or look at the log.")
    except Exception as error:      # never show more than the kind: the message could hold somebody else's text
        annotate("error", f"The check has a fault ({type(error).__name__}) and could not finish.")
    return FAILED


if __name__ == "__main__":
    sys.exit(main())
