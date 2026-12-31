"""The rules, without GitHub."""
import time
import unittest

import support  # noqa: F401
import yaml_subset
from support import BUG, BUG_TEXT, FILLED, IDEA, TEMPLATE
from templates import TemplateError, judge_issue, judge_pull_request, read_form, read_forms, read_pull_request_template


def missing(text, template=TEMPLATE):
    return [(p.kind, p.text) for p in judge_pull_request(text, read_pull_request_template(template))]


class PullRequestText(unittest.TestCase):
    def test_filled(self):
        self.assertEqual([], missing(FILLED))

    def test_windows_line_ends(self):
        self.assertEqual([], missing(FILLED.replace("\n", "\r\n")))
        self.assertEqual([], missing(FILLED, TEMPLATE.replace("\n", "\r\n")))
        self.assertEqual([], missing(FILLED.replace("\n", "\r")))

    def test_empty_misses_everything(self):
        self.assertEqual([("heading missing", "What and why"), ("heading missing", "How it was checked"), ("line missing", "The tests pass"),
                          ("line missing", "The tests pass on a Mac"), ("line missing", "The guides still fit")], missing(""))

    def test_untouched_template(self):
        self.assertEqual([("heading empty", "What and why"), ("heading empty", "How it was checked"), ("line open", "The tests pass"),
                          ("line open", "The tests pass on a Mac"), ("line open", "The guides still fit")], missing(TEMPLATE))

    def test_half_filled(self):
        text = FILLED.replace("Ran it twice.", "").replace("- [x] The tests pass\n", "- [ ] The tests pass\n")
        self.assertEqual([("heading empty", "How it was checked"), ("line open", "The tests pass")], missing(text))

    def test_deleted_heading_and_line(self):
        self.assertEqual([("heading missing", "What and why")], missing(FILLED.replace("## What and why\n", "")))
        self.assertEqual([("line missing", "The tests pass")], missing(FILLED.replace("- [x] The tests pass\n", "")))
        self.assertEqual([("line missing", "The tests pass on a Mac")], missing(FILLED.replace("- [X] The tests pass on a Mac\n", "")))

    def test_reasons(self):
        line = "- [ ] The guides still fit (n/a: nothing to see)"
        for good in ("- [ ] The guides still fit n/a: no guides", "- [ ] The guides still fit - N/A: no guides",
                     "- [ ] The guides still fit (n/a \u2013 no guides)", "- [ ] The guides still fit\n  n/a: no guides",
                     "- [ ] The guides still fit\uff08n/a\uff1a\u7121\u95a2\u4fc2\uff09", "- [x] The guides still fit, all of them"):
            self.assertEqual([], missing(FILLED.replace(line, good)), good)
        for bad in ("- [ ] The guides still fit", "- [ ] The guides still fit n/a", "- [ ] The guides still fit n/a:", "- [ ] The guides still fit (n/a: )",
                    "- [ ] The guides still fit (n/a: reason)", "- [ ] The guides still fit (n/a: -)", "- [ ] The guides still fit banana: yes"):
            self.assertEqual([("line open", "The guides still fit")], missing(FILLED.replace(line, bad)), bad)
        self.assertEqual([("line missing", "The guides still fit")], missing(FILLED.replace(line, "- [ ] n/a: no guides")))

    def test_hints_and_placeholders_are_no_text(self):
        for nothing in ("<!-- my text -->", "<!-- my\ntext\n\nhere -->", "<!-- never closed", "n/a", "TODO", "_No response_", "---", "<br>&nbsp;",
                        "\u200b\u3164", "\U0001f44d", "...", "<!-- a --><!-- b -->", "### Only a heading"):
            self.assertIn(("heading empty", "What and why"), missing(FILLED.replace("The stale run now waits.", nothing)), nothing)
        for something in ("<!-- hint --> text", "n/a: only words", "```\nlog\n```", "\u5909\u66f4", "![](https://example.com/a.png)", "text <!-- open",
                          "`<!--` is a comment", "### More\ntext", "Fixes #3"):
            self.assertEqual([], missing(FILLED.replace("The stale run now waits.", something)), something)

    def test_the_templates_own_lines_are_no_text(self):
        template = "## What\nSay what changes.\n"
        self.assertEqual([("heading empty", "What")], missing(template, template))
        self.assertEqual([], missing(template + "It counts.", template))

    def test_ticks_and_headings_in_code_or_comments(self):
        for before, after in (("```\n", "\n```"), ("~~~~ md\n", "\n~~~\n~~~~"), ("<!--\n", "\n-->")):
            hidden = f"{before}{FILLED.strip()}{after}"
            self.assertEqual({"heading missing", "line missing"}, {kind for kind, _ in missing(hidden)}, before)
            self.assertEqual(5, len(missing(hidden)), before)
        self.assertEqual([("heading missing", "How it was checked")], missing(FILLED.replace("## How", "text <!-- a\n## How").replace("Ran it", "-->\nRan it")))
        ticked = "- [x] The tests pass\n"
        self.assertEqual([("line open", "The tests pass")], missing(FILLED.replace(ticked, "- [ ] The tests pass\n\n```\n" + ticked + "```\n")))
        self.assertEqual([("line missing", "The tests pass")], missing(FILLED.replace(ticked, "`- [x] The tests pass`\n")))
        self.assertEqual([("line missing", "The tests pass")],
                         missing("## What and why\na\n\n    - [x] The tests pass\n\n## How it was checked\nb\n\n- [x] The tests pass on a Mac\n"
                                 "- [x] The guides still fit"))
        self.assertEqual([], missing("```sh\nrun\n```\n<!-- x -->\n" + FILLED + "\n```\nnever closed"))

    def test_small_differences_dont_matter(self):
        self.assertEqual([], missing(FILLED.replace("## What and why", "# what  and WHY ##").replace("- [x]", "* [ x ]").replace("- [X]", "1. [x]")))

    def test_text_under_the_wrong_heading(self):
        text = FILLED.replace("Ran it twice.\n", "") + "\n## Something else\nRan it twice."
        self.assertEqual([("heading empty", "How it was checked")], missing(text))

    def test_headings_that_need_no_text(self):
        template = "# All\n## One\n## List <!-- no text needed -->\n- [ ] a line\n"
        self.assertEqual([], missing("# All\n## One\nyes\n## List\n- [x] a line", template))
        self.assertEqual([("heading missing", "All"), ("heading missing", "List")], missing("## One\nyes\n- [x] a line", template))

    def test_very_large_and_odd_text(self):
        size = 65536
        started = time.monotonic()
        self.assertEqual([], missing(FILLED + "\n" + "many words here\n" * 200_000))
        for odd in ("<!--", "`<!--", "<!---->", "-->", "`" * 7 + " ", "- [ ] The tests pass\n", "# " * 3 + "\n", "#", " ", "\t", "n/a", "n/a:", "```\n", "<br ",
                    "<!--\n", "<!-- -->\n", "- [ ", "&amp;", "[", "a <!--\n", "``<!--`"):
            for start in ("", "## What and why\n", "- [ ] The tests pass "):
                self.assertTrue(missing(start + odd * (size // len(odd))))
                judge_issue(start + odd * (size // len(odd)), read_forms({"a.yml": BUG}))
        for run in range(1, 300):       # many different lengths of ` on one line
            odd = " ".join("`" * n for n in range(1, run))
        missing(odd + "<!--" * 1000)
        self.assertLess(time.monotonic() - started, 30)

    def test_broken_templates_fail(self):
        for template, message in (("", "no heading"), ("just text\n- [ ] a", "no heading"), ("<!-- ## A -->", "no heading"), ("```\n## A\n```", "no heading"),
                                  ("## A\n## a", "twice"), ("## A\n- [ ] b\n- [ ] B", "twice"), ("##\ntext", "without text"),
                                  ("## A\ntext <!-- no text needed -->", "belongs on")):
            with self.assertRaisesRegex(TemplateError, message, msg=template):
                read_pull_request_template(template)


class IssueText(unittest.TestCase):
    forms = read_forms({"bug.yml": BUG, "idea.yml": IDEA, "config.yml": "ignored"})

    def judge(self, text):
        form, problems = judge_issue(text, self.forms)
        return form and form.name, [(p.kind, p.text) for p in problems]

    def test_filled(self):
        self.assertEqual(("Bug", []), self.judge(BUG_TEXT))
        self.assertEqual(("Bug", []), self.judge(BUG_TEXT.replace("\n", "\r\n")))
        self.assertEqual(("Idea", []), self.judge("### What should it do\n\nFly"))

    def test_no_form(self):
        for text in ("", "It is broken", "## Steps\nthree", "```\nnothing\n```"):
            self.assertEqual((None, [("no form", "")]), self.judge(text))

    def test_empty_answers(self):
        self.assertEqual(("Bug", [("heading empty", "Version")]), self.judge(BUG_TEXT.replace("1.2", "_No response_")))
        self.assertEqual(("Bug", [("heading empty", "What happens")]), self.judge(BUG_TEXT.replace("2. It stops", "")))
        for none in ("_No response_", "None", ""):
            self.assertEqual(("Bug", [("heading empty", "System")]), self.judge(BUG_TEXT.replace("Linux", none)))
        self.assertEqual(("Bug", []), self.judge(BUG_TEXT.replace("1.2", "None")))

    def test_deleted_fields(self):
        self.assertEqual(("Bug", [("heading missing", "Version")]), self.judge(BUG_TEXT.replace("### Version\n", "")))
        self.assertEqual(("Bug", []), self.judge(BUG_TEXT.replace("### Log\n\n_No response_\n", "")))
        self.assertEqual(("Bug", [("heading missing", "Before you send it")]), self.judge(BUG_TEXT.split("### Before")[0]))

    def test_checkboxes(self):
        line = "- [x] No passwords are in the text"
        self.assertEqual(("Bug", [("line open", "No passwords are in the text")]), self.judge(BUG_TEXT.replace(line, line.replace("x", " ", 1))))
        self.assertEqual(("Bug", [("line missing", "No passwords are in the text")]), self.judge(BUG_TEXT.replace(line, "")))
        self.assertEqual(("Bug", [("line open", "No passwords are in the text")]),
                         self.judge(BUG_TEXT.replace(line, line.replace("x", " ", 1)).replace("2. It stops", "2. It stops\n" + line)))

    def test_a_log_doesnt_swallow_the_next_fields(self):
        for log in ("```Executing: x\nabc\n...```", "```\nopen", "<!-- open", "# shell comment\n# another", "<a><!-- x --></a>"):
            self.assertEqual(("Bug", []), self.judge(BUG_TEXT.replace("2. It stops", log)), log)

    def test_fields_in_a_comment(self):
        self.assertEqual((None, [("no form", "")]), self.judge(f"<!--\n{BUG_TEXT}\n-->"))

    def test_the_form_with_the_most_fields_wins(self):
        small = BUG[:BUG.index("  - type: textarea")].replace("name: Bug", "name: Small")
        forms = read_forms({"a.yml": small, "b.yml": BUG})
        self.assertEqual("Bug", judge_issue(BUG_TEXT.replace("### System\n", ""), forms)[0].name)
        self.assertEqual("Small", judge_issue("### Version\n\n1", forms)[0].name)


class Forms(unittest.TestCase):
    def test_broken_forms_fail(self):
        for old, new, message in (
                ("name: Bug\n", "", "`name` must"), ("name: Bug", "name: Bug\ncolour: red", "colour"), ("type: input", "type: text", "type must be"),
                ("required: true", "required: \"yes\"", "true or false"), ("label: System", "label: version", "same label"),
                ("    id: version", "    id: a b", "id may only"), ("- Windows", "- linux", "option is there twice"), ("- Windows", "- None", "None"),
                ("- Windows", "- 11", "text on one line"), ("      label: Version", "      labels: Version", "not known"),
                ("- Windows", "- yes", "put quotes"), ("required: true", "required: false", None)):
            self.assertIn(old, BUG)
            if message:
                with self.assertRaisesRegex(TemplateError, message, msg=new):
                    read_form(BUG.replace(old, new), "bug.yml")
        with self.assertRaisesRegex(TemplateError, "nothing could be checked"):
            read_form(BUG.replace("required: true", "required: false"), "bug.yml")
        with self.assertRaisesRegex(TemplateError, "tell the issues apart"):
            read_forms({"a.yml": BUG, "b.yml": BUG})
        with self.assertRaisesRegex(TemplateError, "only issue forms"):
            read_forms({"a.yml": BUG, "old.md": "x"})
        with self.assertRaisesRegex(TemplateError, "no issue form"):
            read_forms({"config.yml": ""})


class Yaml(unittest.TestCase):
    def test_read(self):
        self.assertEqual({"a": "x y", "b": "it's: fine", "c": 'q"\u00e9', "d": ["bug", "a, b"], "e": True, "f": 3, "g": [{"h": "https://a.b/c#d", "i": ["1", "2"]}],
                          "j": "one\n\n  two\n", "k": "one two\nthree", "l": {"m": "last"}},
                         yaml_subset.parse("# top\na: x y   # note\nb: 'it''s: fine'\nc: \"q\\\"\\u00e9\"\nd: [bug, \"a, b\"]\ne: true\nf: 3\ng:\n- h: https://a.b/c#d\n"
                                           "  i:\n    - '1'\n    - \"2\"\nj: |\n  one\n\n    two\n\nk: >-\n  one\n  two\n\n  three\nl:\n   m: last\n"))

    def test_refused(self):
        for text in ("", "a", "a:", "a: b: c", "a: &x 1", "a: *x", "a: !!str 1", "a: {b: c}", "a: yes", "a: No", "a: ~", "a: null", "a: 1.5", "a: 007", "a: 2026-12-31",
                     "a: 12:30", "a: 0x1f", "a: True", "a: 'open", 'a: "open', "a: one\n  two", "a: 1\na: 2", "\ta: 1", "a: b\tc", "a:\n\t- b", "---\na: 1", "a: 1\n---\nb: 2",
                     "a: 1\n  b: 2", "  a: 1\nb: 2", "a:\n  b: 1\n c: 2", "a:\n  - b\n   - c", "a:\n  - - b", "a:\n  -\n    b: 1", "? a", '"a": 1', "a: [b", "a: [[b]]",
                     "a: [b: c]", "a: |+\n  b", "a: |2\n  b", "a: >\n  b\n    \n  c", "a: :b", "on: b", "a: >\n\n  b", "a: |\nb: 1", "a: |\n    b\n  c", "a: >\n  b\n    c", "a: @b", "a: `b`", "a: %b", "a: - b", "a:b", "a: b:",
                     "a: 1_000", "a: .inf", "- a\nb: 1", "a: 'b' c"):
            with self.assertRaises(yaml_subset.YamlError, msg=text):
                yaml_subset.parse(text)


if __name__ == "__main__":
    unittest.main()
