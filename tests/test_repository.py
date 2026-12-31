"""The workflows keep to the rules that make them safe, and the program runs the way they start it."""
import contextlib
import io
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import BUG, ROOT, TEMPLATE, program

SHARED = [ROOT / ".github/workflows" / f"{name}.yml" for name in ("pull-request", "issue", "stale", "validate")]
CALLERS = sorted((ROOT / "examples/workflows").glob("*.yml"))
ALL = sorted((ROOT / ".github/workflows").glob("*.yml")) + CALLERS


def commands(text):
    """The text of each `run:`, with the lines of its block."""
    lines = text.split("\n")
    for n, line in enumerate(lines):
        if match := re.match(r"( *)(?:- )?run:(.*)", line):
            block = [match[2]]
            for following in lines[n + 1:]:
                if following.strip() and len(following) - len(following.lstrip()) <= len(match[1]):
                    break
                block.append(following)
            yield "\n".join(block)


class Workflows(unittest.TestCase):
    def test_no_expression_in_a_command(self):
        found = 0
        for file in ALL:
            for command in commands(file.read_text("utf-8")):
                found += 1
                self.assertNotIn("${{", command, file.name)
        self.assertGreaterEqual(found, 8)

    def test_only_these_expressions(self):
        allowed = {"inputs.runs-on", "inputs.exempt-bots", "inputs.template", "inputs.days", "inputs.dry-run && '--dry-run' || ''", "inputs.dry-run || false",
                   "github.event.pull_request.number", "github.event.issue.number", "github.token", "job.workflow_repository", "job.workflow_sha"}
        for file in SHARED + CALLERS:
            self.assertLessEqual(set(re.findall(r"\$\{\{ (.*?) \}\}", file.read_text("utf-8"))), allowed, file.name)

    def test_everything_is_pinned(self):
        for file in ALL:
            uses = re.findall(r"uses: (.*)", file.read_text("utf-8"))
            self.assertTrue(uses, file.name)
            for line in uses:
                self.assertRegex(line, r"^[\w./-]+@[0-9a-f]{40}( # v[0-9.]+)?$", file.name)

    def test_rights(self):
        wanted = {"pull-request": {"contents: read", "pull-requests: write"}, "issue": {"contents: read", "issues: write"},
                  "stale": {"contents: read", "issues: write"}, "validate": {"contents: read"}}
        for file in SHARED + CALLERS:
            text = file.read_text("utf-8")
            self.assertIn("\npermissions: {}\n", text, file.name)
            rights = set(re.findall(r"^ +([a-z-]+: (?:read|write|none))\b", text, re.MULTILINE))
            self.assertEqual(wanted[file.stem.removeprefix("template-")], rights, file.name)

    def test_the_checker_comes_from_its_own_commit(self):
        for file in SHARED:
            text = file.read_text("utf-8")
            checkouts = text.split("uses: actions/checkout@")[1:]
            self.assertEqual(2 if file.stem == "validate" else 1, len(checkouts), file.name)
            self.assertRegex(checkouts[0], r"^\S+ # \S+\n +with:\n +repository: \$\{\{ job.workflow_repository \}\}\n +ref: \$\{\{ job.workflow_sha \}\}\n"
                                           r" +path: checker\n +persist-credentials: false\n")
            self.assertEqual(len(checkouts), text.count("persist-credentials: false"))
            self.assertLess(text.index("Know the commit"), text.index("actions/checkout@"))

    def test_events(self):
        for file in ALL:
            text = file.read_text("utf-8")
            self.assertNotRegex(text, r"(?m)^ *-? *(pull_request_target|workflow_run)\b", file.name)
        self.assertRegex((ROOT / "examples/workflows/template-pull-request.yml").read_text("utf-8"), r"(?m)^  pull_request:$")
        for name in ("pull-request", "issue"):
            text = (ROOT / f"examples/workflows/template-{name}.yml").read_text("utf-8")
            for event in ("opened", "edited", "reopened"):
                self.assertIn(event, text)

    def test_the_guard_for_the_commit(self):
        guard = next(commands(SHARED[0].read_text("utf-8"))).removeprefix(" |")
        for repository, commit, code in (("o/.github", "a" * 40, 0), ("", "a" * 40, 1), ("o/.github", "", 1), ("o/.github", "main", 1), ("o/app", "a" * 40, 1)):
            done = subprocess.run(["bash", "-e", "-c", guard], env={"REPOSITORY": repository, "COMMIT": commit}, capture_output=True)
            self.assertEqual(code, done.returncode, (repository, commit))


class Program(unittest.TestCase):
    def test_it_starts_alone(self):
        """As the workflows start it: isolated, from another folder, with nothing but Python."""
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "json.py").write_text("raise SystemExit('wrong file')")
            for words, code in ((["pull-request", "--exempt-bots", "dependabot[bot]", "--template", "a.md"], 2), (["issue", "--days", "14"], 2),
                                (["stale", "--days", "14", "--dry-run"], 2), (["validate", folder], 1), (["stale", "--days", "0"], 2), (["other"], 2)):
                done = subprocess.run([sys.executable, "-I", str(ROOT / "template_check"), *words], cwd=folder, env={"PYTHONPATH": folder},
                                      capture_output=True, text=True, timeout=30)
                self.assertEqual(code, done.returncode, done.stderr)
                self.assertNotIn("Traceback", done.stderr)

    def validate(self, files):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in files.items():
                path = Path(folder, ".github", name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, "utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                return program.main(["validate", folder]), output.getvalue()

    def test_validate(self):
        good = {"pull_request_template.md": TEMPLATE, "ISSUE_TEMPLATE/bug.yml": BUG,
                "ISSUE_TEMPLATE/config.yml": "blank_issues_enabled: false\ncontact_links:\n  - name: a\n    url: https://a.b\n    about: c\n"}
        self.assertEqual(0, self.validate(good)[0])
        for name, text, message in (("pull_request_template.md", "text", "no heading"), ("ISSUE_TEMPLATE/bug.yml", "a: &b", "line 1"),
                                    ("ISSUE_TEMPLATE/config.yml", "blank_issues_enabled: true\n", "must be false"),
                                    ("ISSUE_TEMPLATE/config.yml", None, "config.yml is missing"), ("ISSUE_TEMPLATE/bug.yml", None, "no issue form")):
            files = {**good, name: text}
            code, output = self.validate({k: v for k, v in files.items() if v is not None})
            self.assertEqual(1, code)
            self.assertIn(message, output)


if __name__ == "__main__":
    unittest.main()
