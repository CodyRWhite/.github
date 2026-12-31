"""Reads the small part of YAML that issue forms need, and refuses everything else.

Read: maps with plain keys, lists, text on one line (plain or quoted), whole numbers, true and false, blocks after | and >,
and [short, lists]. Whatever YAML could read in two ways is refused with its line number: a form that is understood wrongly
would let issues pass, a form that is refused gets fixed.
"""
import json
import re

KEY = re.compile(r"([A-Za-z_][A-Za-z0-9_-]*):(?:[ ]+(.*))?$")
BLOCK = re.compile(r"([|>])(-?)[ ]*(?:#.*)?$")
DOUBLE = re.compile(r'("(?:[^"\\]|\\.)*")[ ]*(?:#.*)?$')
SINGLE = re.compile(r"'((?:[^']|'')*)'[ ]*(?:#.*)?$")
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)$")
NUMBER_LIKE = re.compile(r"[-+.0-9][-+.0-9_:a-fA-FxXoTZ]*$")
OTHER_WORDS = {"yes", "no", "on", "off", "y", "n", "null", "~", ".inf", "-.inf", "+.inf", ".nan"}


class YamlError(ValueError):
    def __init__(self, line, message):
        super().__init__(f"line {line}: {message}")


def parse(text):
    return _Parser(text).document()


class _Parser:
    def __init__(self, text):
        self.lines = text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n")
        self.at = 0

    def fail(self, message, at=None):
        raise YamlError((self.at if at is None else at) + 1, message)

    def peek(self):
        """The next line that isn't empty or a comment, as (indent, content), or None at the end."""
        while self.at < len(self.lines):
            line = self.lines[self.at]
            content = line.lstrip(" ")
            if content.strip() and not content.startswith("#"):
                if "\t" in content:
                    self.fail("use spaces, not tabs")
                return len(line) - len(content), content.rstrip()
            self.at += 1
        return None

    def document(self):
        first = self.peek()
        if first is None:
            self.fail("the file is empty", 0)
        if first[0]:
            self.fail("the first line must not be indented")
        value = self.block(0)
        if self.peek() is not None:
            self.fail("this line doesn't belong to anything above it")
        return value

    def block(self, indent):
        return self.sequence(indent) if self.is_item(self.peek()[1]) else self.mapping(indent)

    @staticmethod
    def is_item(content):
        return content == "-" or content.startswith("- ")

    def mapping(self, indent):
        result = {}
        while (line := self.peek()) and line[0] >= indent:
            if line[0] > indent:
                self.fail("this line is indented too far, or the text above needs quotes or a | block")
            match = KEY.match(line[1])
            if not match:
                self.fail("expected `key: value`")
            key, rest = match[1], match[2]
            if key.lower() in OTHER_WORDS or key.lower() in ("true", "false"):
                self.fail(f"`{key}` can't be a key")
            if key in result:
                self.fail(f"the key `{key}` is there twice")
            result[key] = self.value(rest, indent)
        return result

    def value(self, rest, indent):
        if rest and not rest.startswith("#"):
            return self.scalar(rest, indent)
        here = self.at
        self.at += 1
        following = self.peek()
        if following and following[0] > indent:
            return self.block(following[0])
        if following and following[0] == indent and self.is_item(following[1]):
            return self.sequence(indent)
        self.fail("this key has no value", here)

    def sequence(self, indent):
        result = []
        while (line := self.peek()) and line[0] == indent and self.is_item(line[1]):
            rest = line[1][1:].lstrip(" ")
            if not rest or rest.startswith("#") or self.is_item(rest):
                self.fail("write the value on the same line as the dash")
            if KEY.match(rest):
                inner = indent + len(line[1]) - len(rest)
                self.lines[self.at] = " " * inner + rest
                result.append(self.mapping(inner))
            else:
                result.append(self.scalar(rest, indent))
        if line and line[0] > indent:
            self.fail("this line is indented too far, or the text above needs quotes or a | block")
        return result

    def scalar(self, text, indent):
        if match := BLOCK.match(text):
            return self.text_block(match[1], match[2], indent)
        if text.startswith("["):
            value = self.short_list(text)
        elif text[0] in "\"'":
            value = self.quoted(text)
        else:
            value = self.plain(re.split(r"\s#", text, maxsplit=1)[0].rstrip())
        self.at += 1
        return value

    def quoted(self, text):
        if match := DOUBLE.match(text):
            try:
                return json.loads(match[1])
            except ValueError:
                self.fail("this text has an escape that isn't read here")
        if match := SINGLE.match(text):
            return match[1].replace("''", "'")
        self.fail("the quotes don't end on this line")

    def plain(self, text):
        if text[0] in "&*!{}[]%@`|>,?:#\"'" or ": " in text or text.endswith(":") or self.is_item(text):
            self.fail("put quotes around this text")
        if text in ("true", "false"):
            return text == "true"
        if NUMBER.match(text):
            return int(text)
        if text.lower() in OTHER_WORDS or text.lower() in ("true", "false") or NUMBER_LIKE.match(text):
            self.fail(f"put quotes around `{text}`, or YAML reads it as something else than text")
        return text

    def short_list(self, text):
        inner = re.match(r"\[(.*)\][ ]*(?:#.*)?$", text)
        if not inner:
            self.fail("the list doesn't end on this line")
        rest, result = inner[1].strip(), []
        while rest:
            match = re.match(r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^,\[\]{}"'#]+)\s*(?:,\s*|$)""", rest)
            if not match:
                self.fail("this list is too difficult: write one value per line, each after a dash")
            word = match[1].strip()
            result.append(self.quoted(word) if word[:1] in ("'", '"') else self.plain(word or ","))
            rest = rest[match.end():]
        return result

    def text_block(self, style, chomp, indent):
        self.at += 1
        lines, inner = [], None
        while self.at < len(self.lines):
            line = self.lines[self.at]
            if line.strip(" "):
                depth = len(line) - len(line.lstrip(" "))
                if depth <= indent:
                    break
                inner = depth if inner is None else inner
                if depth < inner:
                    self.fail("this line is indented less than the first line of its block")
                if style == ">" and line[inner] in " \t":
                    self.fail("a > block can't have lines that are indented further: use |")
                lines.append(line[inner:])
            else:
                if inner is None:
                    self.fail("a block can't start with an empty line")
                if style == ">" and line[inner:]:
                    self.fail("this line has only spaces: empty it")
                lines.append(line[inner:])
            self.at += 1
        while lines and not lines[-1]:
            lines.pop()
        if not lines:
            self.fail("this block is empty", self.at - 1)
        if style == "|":
            text = "\n".join(lines)
        else:
            text, gap = lines[0], 0
            for line in lines[1:]:
                if not line:
                    gap += 1
                    continue
                text += ("\n" * gap if gap else " ") + line
                gap = 0
        return text if chomp else text + "\n"
