"""A small stand-in for GitHub on this computer, and a way to run the check against it."""
import base64
import contextlib
import datetime
import io
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "template_check"))

import importlib.util  # noqa: E402

import github  # noqa: E402

spec = importlib.util.spec_from_file_location("template_check_main", ROOT / "template_check/__main__.py")
program = importlib.util.module_from_spec(spec)
spec.loader.exec_module(program)

PERSON = {"login": "sam", "id": 7, "type": "User"}
HELPER = {"login": "alex", "id": 8, "type": "User"}
OWN = {"login": "github-actions[bot]", "id": 41898282, "type": "Bot"}
DEPENDABOT = {"login": "dependabot[bot]", "id": 49699333, "type": "Bot"}

TEMPLATE = """## What and why
<!-- What changes, and what for? -->

## How it was checked
<!-- Commands, versions, pictures -->

- [ ] The tests pass
- [ ] The tests pass on a Mac
- [ ] The guides still fit <!-- docs/ -->
"""
FILLED = """## What and why
The stale run now waits.

## How it was checked
Ran it twice.

- [x] The tests pass
- [X] The tests pass on a Mac
- [ ] The guides still fit (n/a: nothing to see)
"""
BUG = """name: Bug
description: Something is wrong
labels: [bug]
body:
  - type: markdown
    attributes:
      value: |
        Thanks! Please search first.
  - type: input
    id: version
    attributes:
      label: Version
    validations:
      required: true
  - type: textarea
    attributes:
      label: What happens
      value: |
        1. Start it
    validations:
      required: true
  - type: dropdown
    attributes:
      label: System
      options:
        - Linux
        - Windows
    validations:
      required: true
  - type: textarea
    attributes:
      label: Log
      render: shell
  - type: checkboxes
    attributes:
      label: Before you send it
      options:
        - label: No passwords are in the text
          required: true
        - label: I can help
"""
IDEA = """name: Idea
description: Something new
body:
  - type: textarea
    attributes:
      label: What should it do
    validations:
      required: true
"""
BUG_TEXT = """### Version

1.2

### What happens

1. Start it
2. It stops

### System

Linux

### Log

_No response_

### Before you send it

- [x] No passwords are in the text
- [ ] I can help"""


def ago(**amount):
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(**amount)).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeGitHub:
    """Keeps one repository. `failures` maps (method, part of the path) to a list of (status, headers, body) to answer first."""

    def __init__(self):
        self.files = {".github/pull_request_template.md": TEMPLATE, ".github/ISSUE_TEMPLATE/bug.yml": BUG,
                      ".github/ISSUE_TEMPLATE/idea.yml": IDEA, ".github/ISSUE_TEMPLATE/config.yml": "blank_issues_enabled: false\n"}
        self.items, self.comments, self.events, self.labels = {}, {}, {}, {"bug"}
        self.failures, self.calls, self.refs, self.page = {}, [], [], 100
        self.next_id = 1000
        self.lock = threading.Lock()

    def add(self, number, body, user=PERSON, kind="issue", **more):
        self.items[number] = {"number": number, "body": body, "user": user, "state": "open", "labels": [], "title": "T", "closed_by": None,
                              "kind": kind, **more}
        self.comments.setdefault(number, [])
        self.events.setdefault(number, [])

    def comment(self, number, user, body, at=None):
        self.next_id += 1
        self.comments[number].append({"id": self.next_id, "user": user, "body": body, "updated_at": at or ago()})
        return self.comments[number][-1]

    def label(self, number, actor, name="needs info"):
        self.items[number]["labels"].append({"name": name})
        self.events[number].append({"event": "labeled", "label": {"name": name}, "actor": actor})

    @property
    def writes(self):
        return [call for call in self.calls if call[0] != "GET"]

    def own(self, number):
        return [c for c in self.comments[number] if c["user"] == OWN]

    def answer(self, method, target, data, raw):
        """(status, content, headers)"""
        url = urlsplit(target)
        path, query = unquote(url.path), parse_qs(url.query)
        self.calls.append((method, path))
        for (verb, part), answers in self.failures.items():
            if verb == method and part in path and answers:
                return answers.pop(0)
        assert path.startswith("/repos/o/r"), path
        path = path[len("/repos/o/r"):]
        if method == "GET" and path == "":
            return 200, {"default_branch": "trunk"}, {}
        if method == "GET" and path.startswith("/contents/"):
            return self.contents(path[len("/contents/"):], query, raw)
        if method == "GET" and path == "/issues":
            found = [self.shown(i) for i in self.items.values() if i["state"] == "open"
                     and any(label["name"].lower() == query["labels"][0].lower() for label in i["labels"])]
            return self.paged(found, query, target)
        if path == "/labels" and method == "POST":
            self.labels.add(data["name"])
            return 201, data, {}
        if match := re.fullmatch(r"/labels/(.+)", path):
            return (200, {"name": match[1]}, {}) if match[1] in self.labels else (404, {}, {})
        if match := re.fullmatch(r"/issues/comments/(\d+)", path):
            for number, listed in self.comments.items():
                for comment in listed:
                    if comment["id"] == int(match[1]):
                        if method == "DELETE":
                            listed.remove(comment)
                            return 204, None, {}
                        comment.update(body=data["body"], updated_at=ago())
                        return 200, comment, {}
            return 404, {}, {}
        match = re.fullmatch(r"/(pulls|issues)/(\d+)(/.*)?", path)
        if not match or int(match[2]) not in self.items:
            return 404, {}, {}
        number, rest = int(match[2]), match[3] or ""
        item = self.items[number]
        if rest == "" and method == "GET":
            return (404, {}, {}) if match[1] == "pulls" and item["kind"] != "pull" else (200, self.shown(item), {})
        if rest == "" and method == "PATCH":
            item.update(data, closed_by=OWN if data["state"] == "closed" else None)
            return 200, self.shown(item), {}
        if rest == "/comments" and method == "GET":
            return self.paged(self.comments[number], query, target)
        if rest == "/comments" and method == "POST":
            return 201, self.comment(number, OWN, data["body"]), {}
        if rest == "/events":
            return self.paged(self.events[number], query, target)
        if rest == "/labels" and method == "POST":
            for name in data["labels"]:
                self.label(number, OWN, name)
            return 200, item["labels"], {}
        if rest.startswith("/labels/") and method == "DELETE":
            item["labels"] = [label for label in item["labels"] if label["name"] != rest[len("/labels/"):]]
            return 200, item["labels"], {}
        raise AssertionError(f"{method} {path}")

    @staticmethod
    def shown(item):
        result = {k: v for k, v in item.items() if k != "kind"}
        return {**result, "pull_request": {}} if item["kind"] == "pull" else result

    def contents(self, path, query, raw):
        self.refs.append(query["ref"][0])
        if path in self.files:
            return 200, self.files[path] if raw else {"content": base64.b64encode(self.files[path].encode()).decode()}, {}
        inside = [f[len(path) + 1:] for f in self.files if f.startswith(path + "/")]
        return (200, [{"name": n, "type": "file"} for n in inside], {}) if inside else (404, {}, {})

    def paged(self, found, query, target):
        page, size = int(query["page"][0]), min(self.page, int(query["per_page"][0]))
        more = {"Link": f'<{target}>; rel="next"'} if len(found) > page * size else {}
        return 200, found[(page - 1) * size:page * size], more


class WithGitHub(unittest.TestCase):
    def setUp(self):
        self.hub = hub = FakeGitHub()

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                length = int(self.headers.get("Content-Length") or 0)
                data = json.loads(self.rfile.read(length)) if length else None
                try:
                    with hub.lock:
                        status, content, headers = hub.answer(self.command, self.path, data, "raw" in self.headers["Accept"])
                except Exception as error:
                    status, content, headers = 418, {"message": repr(error)}, {}
                if status == "hang up":
                    self.close_connection = True
                    return
                body = b"" if content is None else content if isinstance(content, bytes) else content.encode() if isinstance(content, str) else json.dumps(content).encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PATCH = do_DELETE = do_PUT = handle_any

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.address = f"http://127.0.0.1:{self.server.server_port}"

    def run_check(self, mode, *options, number=None, event=None, **environment):
        """(exit code, output). The waits between tries are left out."""
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder, "event.json")
            kind = mode.replace("-", "_")
            file.write_text(json.dumps(event if event is not None else {kind: {"number": number, "body": "OLD TEXT", "title": "x"}}), "utf-8")
            values = {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t", "GITHUB_API_URL": self.address, "GITHUB_SERVER_URL": "https://github.com",
                      "GITHUB_EVENT_PATH": str(file), "NO_PROXY": "127.0.0.1", "GITHUB_STEP_SUMMARY": "", **environment}
            self.waits, output = [], io.StringIO()
            with mock.patch.dict(os.environ, values), mock.patch.object(github.GitHub.__init__, "__defaults__",
                    (*github.GitHub.__init__.__defaults__[:-1], self.waits.append)), contextlib.redirect_stdout(output):
                code = program.main([mode, *options])
        return code, output.getvalue()

    def pull(self, body, user=PERSON, **more):
        self.hub.add(5, body, user, kind="pull", **more)
        return self.run_check("pull-request", number=5)
