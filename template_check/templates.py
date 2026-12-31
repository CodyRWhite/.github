"""The rules: what a pull request template or an issue form asks for, and what a text still lacks."""
import re
from dataclasses import dataclass, field

import yaml_subset
from markdown import blocks, heading, normal, says_something, split_lines

NO_TEXT_NEEDED = "<!-- no text needed -->"
REASON = re.compile(r"(?:^|[^a-z0-9])n/a ?[:–—-]+(.*)$")
FIELD_TYPES = {"input", "textarea", "dropdown", "checkboxes", "upload", "markdown"}
ATTRIBUTES = {
    "markdown": {"value"},
    "input": {"label", "description", "placeholder", "value"},
    "textarea": {"label", "description", "placeholder", "value", "render"},
    "dropdown": {"label", "description", "multiple", "options", "default"},
    "checkboxes": {"label", "description", "options"},
    "upload": {"label", "description"},
}


class TemplateError(Exception):
    """The template or form itself is broken. That is never the fault of the person who writes the text."""


@dataclass(frozen=True)
class Problem:
    kind: str       # "heading missing", "heading empty", "line missing", "line open" or "no form"
    text: str = ""


# Checklist lines, the same for both

def has_reason(rest):
    match = REASON.search(rest)
    if not match:
        return False
    reason = match[1].strip(" ._*`)")
    return reason != "reason" and sum(c.isalnum() for c in reason) >= 2


def open_lines(wanted, items):
    """The problems with the checklist lines `wanted`, given the checklist lines that the text has."""
    by_length = sorted(((normal(w), w) for w in wanted), key=lambda pair: -len(pair[0]))
    seen, settled = set(), set()
    for item in items:
        text = normal(item.text)
        for key, _ in by_length:
            if text.startswith(key) and not text[len(key):len(key) + 1].isalnum():
                seen.add(key)
                if item.ticked or has_reason(text[len(key):]):
                    settled.add(key)
                break
    for line in wanted:
        if normal(line) not in seen:
            yield Problem("line missing", line)
        elif normal(line) not in settled:
            yield Problem("line open", line)


# Pull requests

@dataclass
class PullRequestTemplate:
    headings: list      # (text, needs text of its own)
    items: list
    given: set          # the template's own lines, which are no answer


def one_line(text):
    return " ".join(text.split())


def read_pull_request_template(text):
    found = blocks(text)
    without_text = set()
    for line in split_lines(text):
        if NO_TEXT_NEEDED in line:
            marked = heading(line.replace(NO_TEXT_NEEDED, ""))
            if not marked:
                raise TemplateError(f"`{NO_TEXT_NEEDED}` belongs on the line of a heading")
            without_text.add(normal(marked[1]))
    titles = [b for b in found if b.kind == "heading"]
    items = [one_line(b.text) for b in found if b.kind == "item"]
    if not titles:
        raise TemplateError("the pull request template has no heading (a line that starts with #), so nothing could be checked")
    for kind, texts in (("heading", [b.text for b in titles]), ("checklist line", items)):
        keys = [normal(t) for t in texts]
        if "" in keys:
            raise TemplateError(f"the pull request template has a {kind} without text")
        for n, key in enumerate(keys):
            if key in keys[:n]:
                raise TemplateError(f"the pull request template has the {kind} \"{texts[n]}\" twice")
    headings = []
    for n, block in enumerate(titles):
        only_holds_others = n + 1 < len(titles) and titles[n + 1].level > block.level
        headings.append((block.text, not only_holds_others and normal(block.text) not in without_text))
    return PullRequestTemplate(headings, items, {normal(b.text) for b in found if b.kind == "text"})


def judge_pull_request(text, template):
    wanted = {normal(title) for title, _ in template.headings}
    there, filled, items, current, level = set(), set(), [], None, 0
    for block in blocks(text):
        if block.kind == "heading":
            key = normal(block.text)
            if key in wanted:
                current, level = key, block.level
                there.add(key)
            elif block.level <= level:
                current = None
        elif block.kind == "item":
            items.append(block)
        elif current and current not in filled and normal(block.text) not in template.given and says_something(block.text):
            filled.add(current)
    problems = []
    for title, needs_text in template.headings:
        if normal(title) not in there:
            problems.append(Problem("heading missing", title))
        elif needs_text and normal(title) not in filled:
            problems.append(Problem("heading empty", title))
    return problems + list(open_lines(template.items, items))


# Issue forms

@dataclass
class Field:
    kind: str
    label: str
    required: bool = False
    options: list = field(default_factory=list)     # the checkboxes that must be ticked
    given: set = field(default_factory=set)         # lines that are filled in beforehand


@dataclass
class Form:
    file: str
    name: str
    fields: list

    @property
    def labels(self):
        return {normal(f.label) for f in self.fields}


def _need(condition, file, message):
    if not condition:
        raise TemplateError(f"{file}: {message}")


def _is_line(value):
    return isinstance(value, str) and bool(value.strip()) and "\n" not in value.strip()


def _known(mapping, allowed, file, where):
    _need(isinstance(mapping, dict), file, f"{where} must be a list of `key: value` lines")
    unknown = sorted(set(mapping) - allowed)
    _need(not unknown, file, f"{where}: `{', '.join(unknown)}` is not known here")


def _read_yaml(text, file):
    try:
        return yaml_subset.parse(text)
    except yaml_subset.YamlError as error:
        raise TemplateError(f"{file}, {error}") from None


def _flag(mapping, key, file, where):
    value = mapping.get(key, False)
    _need(isinstance(value, bool), file, f"{where}: `{key}` must be true or false")
    return value


def read_form(text, file):
    data = _read_yaml(text, file)
    _known(data, {"name", "description", "title", "labels", "assignees", "projects", "type", "body"}, file, "the form")
    for key in ("name", "description"):
        _need(_is_line(data.get(key)), file, f"`{key}` must be there, as text on one line")
    _need(isinstance(data.get("body"), list), file, "`body` must be there, as a list")
    fields, ids = [], []
    for number, element in enumerate(data["body"], 1):
        where = f"field {number}"
        _known(element, {"type", "id", "attributes", "validations"}, file, where)
        kind = element.get("type")
        _need(isinstance(kind, str) and kind in FIELD_TYPES, file, f"{where}: the type must be one of {', '.join(sorted(FIELD_TYPES))}")
        if "id" in element:
            _need(isinstance(element["id"], str) and re.fullmatch(r"[A-Za-z0-9_-]+", element["id"]), file,
                  f"{where}: the id may only have letters, digits, - and _")
            ids.append(element["id"])
        attributes = element.get("attributes")
        _known(attributes, ATTRIBUTES[kind], file, f"{where}, attributes")
        for key, value in attributes.items():
            if key not in ("options", "multiple", "default"):
                _need(isinstance(value, str) and value.strip(), file, f"{where}: `{key}` must be text")
        validations = element.get("validations", {})
        _known(validations, {"required", "accept"} if kind == "upload" else {"required"}, file, f"{where}, validations")
        required = _flag(validations, "required", file, where)
        if kind == "markdown":
            _need("value" in attributes, file, f"{where}: `value` is missing")
            _need("validations" not in element, file, f"{where}: text to read can't be required")
            continue
        _need(_is_line(attributes.get("label")), file, f"{where}: `label` must be there, as text on one line")
        fields.append(Field(kind, one_line(attributes["label"]), required))
        if kind == "textarea" and "value" in attributes:
            fields[-1].given = {normal(line) for line in split_lines(attributes["value"])}
        if kind in ("dropdown", "checkboxes"):
            options = attributes.get("options")
            _need(isinstance(options, list) and options, file, f"{where}: `options` must be a list")
            names = options
            if kind == "checkboxes":
                _need("validations" not in element, file, f"{where}: write `required` at each option of checkboxes")
                for option in options:
                    _known(option, {"label", "required"}, file, f"{where}, options")
                names = [option.get("label") for option in options]
                fields[-1].options = [one_line(option["label"]) for option in options
                                      if _flag(option, "required", file, where) and _is_line(option.get("label"))]
            else:
                _flag(attributes, "multiple", file, where)
                default = attributes.get("default", 0)
                _need(type(default) is int and 0 <= default < len(options), file, f"{where}: `default` must be the number of an option")
            _need(all(_is_line(name) for name in names), file, f"{where}: each option must be text on one line")
            _need(len({normal(name) for name in names}) == len(names), file, f"{where}: an option is there twice")
            _need(kind == "checkboxes" or "none" not in map(normal, names), file, f"{where}: GitHub doesn't allow the option \"None\"")
    labels = [normal(f.label) for f in fields]
    _need(len(set(labels)) == len(labels), file, "two fields have the same label")
    _need(len(set(ids)) == len(ids), file, "two fields have the same id")
    _need(any(f.required or f.options for f in fields), file, "no field is required, so nothing could be checked")
    return Form(file, data["name"].strip(), fields)


def read_forms(files):
    """The forms from {file name: text}. The settings file config.yml isn't one of them."""
    forms = []
    for file, text in sorted(files.items()):
        if file.lower() in ("config.yml", "config.yaml"):
            continue
        _need(file.lower().endswith((".yml", ".yaml")), file, "only issue forms (.yml) can be checked")
        form = read_form(text, file)
        for other in forms:
            _need(other.labels != form.labels, file, f"it has the same fields as {other.file}, so nobody can tell the issues apart")
        forms.append(form)
    if not forms:
        raise TemplateError("there is no issue form in .github/ISSUE_TEMPLATE")
    return forms


def check_config(text, file):
    data = _read_yaml(text, file)
    _known(data, {"blank_issues_enabled", "contact_links"}, file, "the settings")
    _need(data.get("blank_issues_enabled") is False, file, "`blank_issues_enabled` must be false")
    links = data.get("contact_links", [])
    _need(isinstance(links, list), file, "`contact_links` must be a list")
    for link in links:
        _known(link, {"name", "url", "about"}, file, "a contact link")
        _need(all(_is_line(link.get(key)) for key in ("name", "url", "about")), file, "a contact link needs name, url and about")


def match_form(text, forms):
    """The form that the text was made from: the one with the most fields in the text, then the one with the fewest others."""
    there = {normal(b.text) for b in blocks(text, set().union(*(f.labels for f in forms))) if b.kind == "heading"}
    best = max(forms, key=lambda form: (len(form.labels & there), -len(form.labels - there)))
    return best if best.labels & there else None


def judge_issue(text, forms):
    """(form or None, problems)"""
    form = match_form(text, forms)
    if form is None:
        return None, [Problem("no form")]
    fields = {normal(f.label): f for f in form.fields}
    there, filled, items, current = set(), set(), {key: [] for key in fields}, None
    for block in blocks(text, set(fields)):
        if block.kind == "heading" and normal(block.text) in fields:
            current = normal(block.text)
            there.add(current)
        elif current is None:
            continue
        elif block.kind == "item":      # any other heading is part of an answer, such as a log with # lines
            items[current].append(block)
            if says_something(block.text):
                filled.add(current)
        elif current not in filled and normal(block.text) not in fields[current].given and says_something(block.text):
            if fields[current].kind != "dropdown" or normal(block.text) != "none":
                filled.add(current)
    problems = []
    for key, wanted in fields.items():
        if not wanted.required and not wanted.options:
            continue
        if key not in there:
            problems.append(Problem("heading missing", wanted.label))
        elif wanted.options:
            problems.extend(open_lines(wanted.options, items[key]))
        elif key not in filled:
            problems.append(Problem("heading empty", wanted.label))
    return form, problems
