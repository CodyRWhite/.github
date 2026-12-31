"""The few calls to GitHub that the check needs. Anything unexpected is an error: the check never passes on a guess."""
import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

TRIES = 3
LONGEST_WAIT = 60
MOST_PAGES = 100


class GitHubError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the token to another address."""

    def redirect_request(self, *_):
        return None


class GitHub:
    def __init__(self, repository, token, api="https://api.github.com", dry_run=False, say=print, sleep=time.sleep):
        if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", repository or ""):
            raise GitHubError("GITHUB_REPOSITORY must be OWNER/NAME")
        if not token:
            raise GitHubError("GITHUB_TOKEN is empty")
        self.root = f"{api.rstrip('/')}/repos/{repository}"
        self.token, self.dry_run, self.say, self.sleep = token, dry_run, say, sleep
        self.opener = urllib.request.build_opener(_NoRedirect)

    def request(self, method, path, data=None, raw=False):
        """(content, headers). Only calls that GitHub refused, or that can be repeated without harm, are tried again."""
        if method != "GET" and self.dry_run:
            self.say(f"Dry run, not done: {method} {path}")
            return {}, {}
        shown = f"{method} {path.split('?')[0] or 'the repository'}"
        for attempt in range(1, TRIES + 1):
            request = urllib.request.Request(self.root + path, method=method, headers={
                "Authorization": f"Bearer {self.token}", "User-Agent": "template-check", "X-GitHub-Api-Version": "2022-11-28",
                "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"})
            if data is not None:
                request.data = json.dumps(data).encode()
                request.add_header("Content-Type", "application/json")
            wait, status = 2 ** attempt, None
            try:
                with self.opener.open(request, timeout=30) as answer:
                    content = answer.read()
                    if raw:
                        return content.decode("utf-8"), answer.headers
                    return (json.loads(content) if content else {}), answer.headers
            except urllib.error.HTTPError as error:
                with error:
                    status, headers = error.code, error.headers
                limited = status == 429 or status == 403 and ("retry-after" in headers or headers.get("x-ratelimit-remaining") == "0")
                reason = f"GitHub answered {status}"
                if limited:
                    reason += " (rate limit)"
                    wait = self.wait_for(headers, wait)
                elif status == 403:
                    reason += ": the workflow's token may not do this. Look at `permissions` in the calling workflow"
                again = limited or status >= 500 and method != "POST"
            except (OSError, http.client.HTTPException) as error:
                reason, again = f"no answer from GitHub ({type(error).__name__})", method != "POST"
            except ValueError:
                raise GitHubError(f"{shown}: the answer can't be read") from None
            if not again or attempt == TRIES or wait > LONGEST_WAIT:
                raise GitHubError(f"{shown}: {reason}", status)
            self.sleep(wait)

    @staticmethod
    def wait_for(headers, otherwise):
        try:
            if "retry-after" in headers:
                return max(1, int(headers["retry-after"]))
            return max(1, int(headers["x-ratelimit-reset"]) - int(time.time()) + 1)
        except (TypeError, ValueError):
            return otherwise

    def one(self, path):
        content, _ = self.request("GET", path)
        if not isinstance(content, dict):
            raise GitHubError(f"GET {path}: the answer isn't what was expected")
        return content

    def all(self, path):
        result = []
        for page in range(1, MOST_PAGES + 1):
            content, headers = self.request("GET", f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            if not isinstance(content, list):
                raise GitHubError(f"GET {path}: the answer isn't a list")
            result += content
            if 'rel="next"' not in (headers.get("link") or ""):
                return result
        raise GitHubError(f"GET {path}: more than {MOST_PAGES} pages")

    def send(self, method, path, data=None):
        return self.request(method, path, data)[0]

    # Files of the default branch

    def default_branch(self):
        branch = self.one("").get("default_branch")
        if not isinstance(branch, str) or not branch:
            raise GitHubError("GitHub didn't say which branch is the default")
        return branch

    def file(self, path, branch):
        return self.request("GET", self._contents(path, branch), raw=True)[0]

    def folder(self, path, branch):
        content, _ = self.request("GET", self._contents(path, branch))
        if not isinstance(content, list):
            raise GitHubError(f"{path} isn't a folder")
        return [entry["name"] for entry in content if entry["type"] == "file"]

    @staticmethod
    def _contents(path, branch):
        return f"/contents/{urllib.parse.quote(path)}?ref={urllib.parse.quote(branch, safe='')}"
