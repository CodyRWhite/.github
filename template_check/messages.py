"""The one comment that the check keeps on a pull request or an issue: its text, and the hidden line that remembers the state."""
import json
import re

STATE = re.compile(r"<!-- template-check v1 (\{[^\n]*\}) -->(?:\n|$)")
MOST_LINES = 40


def with_state(state, text):
    return f"<!-- template-check v1 {json.dumps(state, sort_keys=True)} -->\n{text}"


def read_state(body):
    """The remembered state, {} if it can't be read, None if the text doesn't start with the hidden line."""
    match = STATE.match((body or "").replace("\r\n", "\n"))
    if not match:
        return None
    try:
        state = json.loads(match[1])
    except ValueError:
        return {}
    return state if isinstance(state, dict) else {}


def _listed(problems, noun):
    says = {
        "heading missing": f"**{{}}**: this {noun} is missing. Put it back, with your text below it.",
        "heading empty": "**{}**: there is no text yet.",
        "line missing": "**Checklist:** this line is missing. Put it back, ticked: {}",
        "line open": "**Checklist:** this line isn't ticked: {}",
    }
    lines = [f"- {says[p.kind].format(p.text)}" for p in problems[:MOST_LINES]]
    if len(problems) > MOST_LINES:
        lines.append(f"- and {len(problems) - MOST_LINES} more")
    return "\n".join(lines)


def _rules(problems):
    rules = []
    if any(p.kind.startswith("line") for p in problems):
        rules.append("A checklist line that doesn't fit gets the reason after it: `- [ ] The line (n/a: only the docs change)`.")
    if any(p.kind.startswith("heading") for p in problems):
        rules.append("Hints in `<!-- -->` don't count as text. If there is nothing to say, write `n/a:` and why.")
    return " ".join(rules)


def pull_request_open(problems, template_link):
    return (f"### Almost There\n\nThanks for the pull request! Its description still needs this:\n\n{_listed(problems, 'heading')}\n\n"
            f"{_rules(problems)}\n\n**Edit the description** and the check runs again by itself. The [template]({template_link}) has all "
            "headings and lines to copy from.")


def pull_request_done():
    return "### All Filled In\n\nThanks! Nothing is missing from the description."


def _issue_needs(form, forms, problems, new_link):
    if form:
        return f"{_listed(problems, 'heading')}\n\n{_rules(problems)}"
    fields = "\n".join(f"- **{f.name}:** " + ", ".join(f"`### {x.label}`" for x in f.fields if x.required or x.options) for f in forms)
    return ("It doesn't use one of the issue forms, so the details that are needed to help can't be found.\n\n"
            f"Either open a [new issue with a form]({new_link}) and close this one, or edit this text so that it has the headings of the "
            f"form that fits, each with your answer below it:\n\n{fields}")


def issue_open(form, forms, problems, new_link, days):
    return (f"### A Few Details Are Missing\n\nThanks for the issue!{' It still needs this:' if form else ''}\n\n"
            f"{_issue_needs(form, forms, problems, new_link)}\n\n**Edit the issue's text** and the label `needs info` goes away by itself "
            f"once everything is there. Without an edit or an answer from you, the issue closes after {days} days.")


def issue_closed(form, forms, problems, new_link, days):
    return (f"### Closed for Now\n\nThere was no answer for {days} days, so this issue is closed. It isn't lost: **edit the text**, and it "
            f"opens again by itself once everything is there.{' It still needs this:' if form else ''}\n\n"
            f"{_issue_needs(form, forms, problems, new_link)}")


def issue_done():
    return "### All Filled In\n\nThanks! All the details are there."
