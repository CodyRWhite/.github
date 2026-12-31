"""The whole check against a stand-in for GitHub."""
import contextlib
import io
import re
import tempfile
import time
import unittest
from pathlib import Path

from support import (BUG, BUG_TEXT, DEPENDABOT, FILLED, HELPER, OWN, PERSON, TEMPLATE, WithGitHub, ago)

HALF = BUG_TEXT.replace("1.2", "_No response_")


class PullRequests(WithGitHub):
    def test_not_filled_in(self):
        code, output = self.pull("")
        self.assertEqual(1, code)
        self.assertIn("::error", output)
        [comment] = self.hub.own(5)
        for part in ("What and why", "How it was checked", "The tests pass on a Mac", "/o/r/blob/trunk/.github/pull_request_template.md"):
            self.assertIn(part, comment["body"])
        self.assertEqual({"trunk"}, set(self.hub.refs))

    def test_one_comment_through_its_whole_life(self):
        self.assertEqual(1, self.pull(None)[0])
        first = self.hub.own(5)[0]["id"]
        self.hub.items[5]["body"] = FILLED.replace("Ran it twice.", "")
        self.assertEqual(1, self.run_check("pull-request", number=5)[0])
        self.assertNotIn("What and why", self.hub.own(5)[0]["body"])
        self.hub.items[5]["body"] = FILLED
        self.assertEqual((0, ""), (self.run_check("pull-request", number=5)[0], ""))
        [comment] = self.hub.own(5)
        self.assertEqual(first, comment["id"])
        self.assertIn("All Filled In", comment["body"])
        before = len(self.hub.writes)
        self.run_check("pull-request", number=5)
        self.assertEqual(before, len(self.hub.writes))

    def test_filled_in_from_the_start_gets_no_comment(self):
        code, _ = self.pull(FILLED)
        self.assertEqual((0, []), (code, self.hub.writes))

    def test_the_text_comes_from_github_not_from_the_event(self):
        self.hub.add(5, "", kind="pull")
        self.assertEqual(1, self.run_check("pull-request", event={"pull_request": {"number": 5, "body": FILLED}})[0])
        self.hub.items[5]["body"] = FILLED
        self.assertEqual(0, self.run_check("pull-request", event={"pull_request": {"number": 5, "body": ""}})[0])

    def test_the_template_of_the_pull_request_doesnt_count(self):
        self.hub.files[".github/pull_request_template.md"] = TEMPLATE
        code, _ = self.pull("## Easy\nyes", head={"ref": "x", "sha": "0" * 40})
        self.assertEqual(1, code)
        self.assertFalse([c for c in self.hub.calls if "x" == c[1]])

    def test_exempt_is_the_account_not_the_text(self):
        self.assertEqual((0, []), (self.pull("", DEPENDABOT)[0], self.hub.writes))
        for user in ({**PERSON, "login": "dependabot[bot]"}, {**PERSON, "login": "dependabot"}, {**DEPENDABOT, "login": "dependabot"},
                     {**DEPENDABOT, "login": "other[bot]"}, {**DEPENDABOT, "type": "Organization"}, None, {}):
            self.assertEqual(1, self.pull("dependabot[bot] <!-- dependabot[bot] -->", user, title="dependabot[bot]")[0], user)
        self.hub.add(5, "", {**DEPENDABOT, "login": "other[bot]"}, kind="pull")
        self.assertEqual(0, self.run_check("pull-request", "--exempt-bots", "dependabot[bot], Other[bot]", number=5)[0])
        for wrong in ("sam", "*", "a[bot];b"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.run_check("pull-request", "--exempt-bots", wrong, number=5)

    def test_comments_of_others_with_the_marker(self):
        self.pull("")
        body = self.hub.comments[5].pop()["body"]
        others = [self.hub.comment(5, user, body) for user in (PERSON, {**OWN, "type": "User"}, {**OWN, "login": "github-actions"}, DEPENDABOT)]
        others.append(self.hub.comment(5, OWN, "Another workflow says:\n" + body))
        others.append(self.hub.comment(5, None, body))
        self.assertEqual(1, self.run_check("pull-request", number=5)[0])
        self.assertEqual(7, len(self.hub.comments[5]))
        self.hub.items[5]["body"] = FILLED
        self.assertEqual(0, self.run_check("pull-request", number=5)[0])
        self.assertEqual(7, len(self.hub.comments[5]))
        self.assertEqual([body] * 4, [c["body"] for c in others[:4]])

    def test_two_own_comments_become_one(self):
        self.pull("")
        self.hub.comment(5, OWN, self.hub.own(5)[0]["body"])
        self.run_check("pull-request", number=5)
        self.assertEqual(1, len(self.hub.own(5)))

    def test_the_own_comment_is_found_on_a_later_page(self):
        self.hub.page = 3
        self.hub.add(5, "", kind="pull")
        for n in range(10):
            self.hub.comment(5, PERSON, f"comment {n}")
        self.run_check("pull-request", number=5)
        self.run_check("pull-request", number=5)
        self.assertEqual((11, 1), (len(self.hub.comments[5]), len(self.hub.own(5))))

    def test_closed_gets_the_result_but_no_comment(self):
        self.assertEqual((1, []), (self.pull("", state="closed")[0], self.hub.writes))

    def test_from_a_fork_there_is_a_summary_instead_of_a_comment(self):
        other, gone, same = {"repo": {"full_name": "sam/r"}}, {"repo": None}, {"repo": {"full_name": "O/R"}}
        for head, code in ((other, 1), (gone, 1), (same, 2), ({}, 2), (None, 2)):
            with tempfile.TemporaryDirectory() as folder:
                summary = Path(folder, "summary.md")
                self.hub.failures = {("POST", "/issues/5/comments"): [(403, {}, {})]}
                self.hub.add(5, "", kind="pull", head=head)
                self.assertEqual(code, self.run_check("pull-request", number=5, GITHUB_STEP_SUMMARY=str(summary))[0], head)
                self.assertIn("**What and why**", summary.read_text("utf-8"))

    def test_from_a_fork_other_faults_still_count(self):
        self.hub.failures = {("GET", "/issues/5/comments"): [(404, {}, {})]}
        self.assertEqual(2, self.pull("", head={"repo": {"full_name": "sam/r"}})[0])

    def test_dry_run_writes_nothing(self):
        self.hub.add(5, "", kind="pull")
        code, output = self.run_check("pull-request", "--dry-run", number=5)
        self.assertEqual((1, []), (code, self.hub.writes))
        self.assertIn("Dry run, not done: POST /issues/5/comments", output)

    def test_text_that_looks_like_a_command(self):
        for text in ("::set-output name=a::b", "::add-mask::x", "::stop-commands::y", "`id`", "$(id)", "${{ github.token }}", "'; id; #", "##[error]x", "%0A::error::x"):
            code, output = self.pull(f"{text}\n\r{text}\u2028{text}\n## {text}\n- [ ] {text}")
            self.assertEqual(1, code)
            self.assertNotIn(text, output)
            self.assertNotIn(text, self.hub.own(5)[0]["body"])

    def test_a_template_that_looks_like_a_command(self):
        self.hub.files[".github/pull_request_template.md"] = "## ::add-mask::a\n## ##[error]b\n## x\u2028::error::c\n"
        code, output = self.pull("")
        self.assertEqual(1, code)
        commands = [line for line in output.splitlines() if line.lstrip().startswith("::") or "##[" in line]
        self.assertEqual(1, len(commands), commands)
        self.assertNotIn("::add-mask::", output)

    def test_unicode(self):
        self.hub.files[".github/pull_request_template.md"] = "## \u00dcber \U0001f680\n- [ ] Gepr\u00fcft\n"
        self.assertEqual(1, self.pull("")[0])
        self.assertIn("\u00dcber \U0001f680", self.hub.own(5)[0]["body"])
        self.assertEqual(0, self.pull("## U\u0308ber \U0001f680\n\u5909\u66f4 \ud800\n- [x] Gepru\u0308ft")[0])

    def test_template_missing_or_broken(self):
        for text, message in ((None, "isn't on the default branch"), ("no headings", "no heading")):
            if text is None:
                del self.hub.files[".github/pull_request_template.md"]
            else:
                self.hub.files[".github/pull_request_template.md"] = text
            code, output = self.pull(FILLED)
            self.assertEqual((2, []), (code, self.hub.writes))
            self.assertIn(message, output)
        self.hub.files["docs/other.md"] = TEMPLATE
        self.assertEqual(0, self.run_check("pull-request", "--template", "docs/other.md", number=5)[0])


class Failures(WithGitHub):
    """Whatever goes wrong on the way: the check fails and says so."""

    def fails(self, method, part, *answers, body=FILLED, code=2):
        self.hub.failures = {(method, part): list(answers)}
        result, output = self.pull(body)
        self.assertEqual(code, result, (part, answers, output))
        self.assertNotIn("Traceback", output)
        return output

    def test_each_call_can_fail(self):
        for part in ("/pulls/5", "/contents/", "/issues/5/comments"):
            for status in (400, 401, 403, 404, 410, 418, 301, 302):
                output = self.fails("GET", part, (status, {}, {"Location": "http://127.0.0.1:1/"}))
                self.assertIn("::error", output)
        self.assertIn("permissions", self.fails("POST", "/issues/5/comments", (403, {}, {}), body=""))

    def test_strange_answers(self):
        for part, content in (("/pulls/5", []), ("/pulls/5", {}), ("/pulls/5", {"body": 3, "user": PERSON}), ("/pulls/5", "no json"), ("/pulls/5", None),
                              ("/issues/5/comments", {}), ("/issues/5/comments", ["x"])):
            self.fails("GET", part, (200, content, {}))
        self.assertIn("isn't what was expected", self.fails("GET", "/pulls/5", (200, [], {})))
        self.assertIn("can't be read", self.fails("GET", "/contents/", (200, b"## \xff\xfe", {})))

    def test_short_faults_are_tried_again(self):
        self.fails("GET", "/pulls/5", (502, {}, {}), ("hang up", {}, {}), code=0)
        self.assertEqual([2, 4], self.waits)
        self.fails("GET", "/pulls/5", *[(500, {}, {})] * 3)
        self.fails("GET", "/pulls/5", *[("hang up", {}, {})] * 3)

    def test_rate_limits(self):
        self.fails("GET", "/pulls/5", (429, {}, {"Retry-After": "7"}), (403, {}, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 20)}), code=0)
        self.assertEqual(7, self.waits[0])
        self.assertTrue(18 <= self.waits[1] <= 22)
        output = self.fails("GET", "/pulls/5", (403, {}, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 3000)}))
        self.assertIn("rate limit", output)
        self.assertEqual([], self.waits)
        self.fails("GET", "/pulls/5", *[(429, {}, {})] * 3)

    def test_a_comment_is_never_sent_twice(self):
        self.fails("POST", "/issues/5/comments", (502, {}, {}), body="")
        self.assertEqual(1, len([c for c in self.hub.calls if c[0] == "POST"]))

    def test_event_and_settings(self):
        self.hub.add(5, FILLED, kind="pull")
        for event in ({}, [], {"pull_request": {}}, {"pull_request": {"number": "5"}}, {"pull_request": {"number": True}}, {"issue": {"number": 5}}):
            self.assertEqual(2, self.run_check("pull-request", event=event)[0], event)
        for name, value in (("GITHUB_TOKEN", ""), ("GITHUB_REPOSITORY", ""), ("GITHUB_REPOSITORY", "o/r/../x"), ("GITHUB_EVENT_PATH", "/nowhere"),
                            ("GITHUB_API_URL", "http://127.0.0.1:1")):
            self.assertEqual(2, self.run_check("pull-request", number=5, **{name: value})[0], name)

    def test_issues_fail_as_well(self):
        self.hub.add(1, HALF)
        for part in ("/issues/1", "/contents/", "/issues/1/comments"):
            self.hub.failures = {("GET", part): [(404, {}, {})]}
            self.assertEqual(2, self.run_check("issue", number=1)[0])
        self.hub.files[".github/ISSUE_TEMPLATE/bug.yml"] = BUG.replace("type: input", "type: &x input")
        code, output = self.run_check("issue", number=1)
        self.assertEqual((2, []), (code, self.hub.writes))
        self.assertIn("bug.yml, line", output)


class Issues(WithGitHub):
    def check(self, body=None, number=1, **more):
        if body is not None:
            self.hub.add(number, body, **more)
        code, output = self.run_check("issue", number=number)
        self.assertEqual(0, code, output)
        return self.hub.items[number]

    @staticmethod
    def labelled(issue):
        return "needs info" in [label["name"] for label in issue["labels"]]

    def test_life_of_an_issue(self):
        issue = self.check(HALF)
        self.assertTrue(self.labelled(issue))
        self.assertIn("needs info", self.hub.labels)
        [comment] = self.hub.own(1)
        self.assertIn("**Version**", comment["body"])
        self.assertIn("14 days", comment["body"])
        issue["body"] = BUG_TEXT
        self.check()
        self.assertFalse(self.labelled(issue))
        self.assertIn("All Filled In", self.hub.own(1)[0]["body"])
        self.assertEqual(1, len(self.hub.comments[1]))

    def test_complete_from_the_start(self):
        self.check(BUG_TEXT)
        self.assertEqual([], self.hub.writes)

    def test_without_a_form(self):
        self.check("It broke")
        body = self.hub.own(1)[0]["body"]
        for part in ("`### Version`", "`### What should it do`", "https://github.com/o/r/issues/new/choose"):
            self.assertIn(part, body)

    def test_a_label_from_a_person_stays(self):
        self.hub.add(1, BUG_TEXT)
        self.hub.label(1, HELPER)
        self.assertTrue(self.labelled(self.check()))

    def test_exempt_and_closed(self):
        self.check("", user=DEPENDABOT)
        self.check("", number=2, state="closed", closed_by=HELPER)
        self.assertEqual([], self.hub.writes)

    def test_label_made_by_another_run(self):
        self.hub.failures = {("POST", "/repos/o/r/labels"): [(422, {}, {})]}
        self.assertTrue(self.labelled(self.check(HALF)))

    def test_a_pull_request_is_no_issue(self):
        self.hub.add(5, "", kind="pull")
        self.assertEqual(2, self.run_check("issue", number=5)[0])


class Stale(WithGitHub):
    def ask(self, number=1, age=15, body=HALF, **more):
        self.hub.add(number, body, **more)
        self.run_check("issue", number=number)
        [comment] = self.hub.own(number)
        self.age(comment, age)
        self.hub.calls.clear()
        return self.hub.items[number]

    @staticmethod
    def age(comment, days):
        comment["body"] = re.sub(r'"asked": "[^"]*"', f'"asked": "{ago(days=days)}"', comment["body"])

    def stale(self, *options, code=0):
        result, output = self.run_check("stale", *options)
        self.assertEqual(code, result, output)
        return output

    def test_closes_and_opens_again(self):
        issue = self.ask()
        self.stale()
        self.assertEqual(("closed", "not_planned"), (issue["state"], issue["state_reason"]))
        [comment] = self.hub.comments[1]
        self.assertIn("Closed for Now", comment["body"])
        self.assertLess(self.hub.calls.index(("PATCH", f"/repos/o/r/issues/comments/{comment['id']}")), self.hub.calls.index(("PATCH", "/repos/o/r/issues/1")))
        issue["body"] = HALF + " "
        self.run_check("issue", number=1)
        self.assertEqual("closed", issue["state"])
        issue["body"] = BUG_TEXT
        self.run_check("issue", number=1)
        self.assertEqual(("open", []), (issue["state"], issue["labels"]))
        self.assertEqual(1, len(self.hub.comments[1]))

    def test_an_issue_that_a_person_closed_stays_closed(self):
        issue = self.ask()
        self.stale()
        issue.update(body=BUG_TEXT, closed_by=HELPER)
        self.run_check("issue", number=1)
        self.assertEqual("closed", issue["state"])

    def test_opened_again_by_a_person_starts_over(self):
        issue = self.ask()
        self.stale()
        issue.update(state="open")
        self.stale()
        self.assertEqual("open", issue["state"])
        self.run_check("issue", number=1)
        self.stale()
        self.assertEqual("open", issue["state"])

    def test_not_before_the_time(self):
        issue = self.ask(age=13.9)
        self.stale()
        self.assertEqual(("open", []), (issue["state"], self.hub.writes))
        self.stale("--days", "13")
        self.assertEqual("closed", issue["state"])

    def test_an_answer_of_the_author_keeps_it_open(self):
        for number, (user, before, state) in enumerate(((PERSON, 3, "open"), (HELPER, 3, "closed"), (PERSON, 20, "closed")), 1):
            issue = self.ask(number)
            self.hub.comment(number, user, "I will look", ago(days=before))
            self.stale()
            self.assertEqual(state, issue["state"], (user, before))

    def test_the_answer_is_on_a_later_page(self):
        self.hub.page = 2
        issue = self.ask()
        for _ in range(5):
            self.hub.comment(1, HELPER, "hm", ago(days=2))
        self.hub.comment(1, PERSON, "here", ago(days=1))
        self.stale()
        self.assertEqual("open", issue["state"])

    def test_an_edit_that_no_run_saw(self):
        issue = self.ask()
        issue["body"] = HALF + "\n\nmore"
        self.stale()
        self.assertEqual("open", issue["state"])
        self.assertTrue(issue["labels"])
        self.stale()
        self.assertEqual("open", issue["state"])
        done = self.ask(2)
        done["body"] = BUG_TEXT
        self.stale()
        self.assertEqual(("open", []), (done["state"], done["labels"]))

    def test_only_its_own_label_and_request(self):
        by_person = self.ask(1)
        self.hub.events[1][-1]["actor"] = HELPER
        self.hub.add(2, HALF)
        self.hub.label(2, OWN)
        self.hub.add(3, HALF)
        self.hub.label(3, OWN)
        self.hub.comment(3, PERSON, self.hub.own(1)[0]["body"], ago(days=20))
        self.hub.add(4, HALF)
        self.hub.label(4, HELPER)
        broken = self.ask(6)
        self.hub.own(6)[0]["body"] = "<!-- template-check v1 {broken} -->\n"
        self.hub.add(5, "", kind="pull")
        self.hub.label(5, OWN)
        self.hub.calls.clear()
        self.stale()
        self.assertEqual([], self.hub.writes)
        self.assertEqual("open", by_person["state"])
        self.assertEqual("open", broken["state"])

    def test_dry_run(self):
        issue = self.ask()
        output = self.stale("--dry-run")
        self.assertEqual(("open", []), (issue["state"], self.hub.writes))
        self.assertIn("Issue 1: would be closed", output)

    def test_many_issues_and_one_fault(self):
        self.hub.page = 2
        issues = [self.ask(n) for n in range(1, 6)]
        self.hub.failures = {("GET", "/issues/2/comments"): [(404, {}, {})]}
        self.stale(code=2)
        self.assertEqual(["closed", "open", "closed", "closed", "closed"], [i["state"] for i in issues])

    def test_the_list_cant_be_read(self):
        self.ask()
        self.hub.failures = {("GET", "/repos/o/r/issues"): [(403, {}, {})]}
        self.stale(code=2)


if __name__ == "__main__":
    unittest.main()
