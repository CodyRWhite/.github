"""Splits the text of a pull request or an issue into headings, checklist lines and other text, the way GitHub shows it.

Hints in comments are left out, and nothing in a code block counts as a heading or a checklist line. Every step looks at each
character a fixed number of times, so that a very large or odd text can't keep the check busy.
"""
import bisect
import html
import re
import unicodedata
from dataclasses import dataclass

FENCE = re.compile(r"[ \t]*(?:(?:[-*+]|[0-9]{1,9}[.)])[ \t]+)?(`{3,}|~{3,})(.*)$")
HEADING = re.compile(r" {0,3}(#{1,6})(?=[ \t]|$)")
ITEM = re.compile(r"[ \t]*(?:[-*+]|[0-9]{1,9}[.)])[ \t]+\[[ \t]{0,3}([xX]?)[ \t]{0,3}\][ \t]+(.*)$")
BULLET = re.compile(r"[ \t]*(?:[-*+]|[0-9]{1,9}[.)])(?:[ \t]|$)")
EMPTY_TAG = re.compile(r"</?(?:br|hr|p|div|span|b|i|em|strong|sub|sup|details|summary)[ ]?/?>", re.IGNORECASE)
INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad\u115f\u1160\u3164\uffa0"))
PLACEHOLDERS = {"n/a", "na", "todo", "tbd", "no response"}


@dataclass
class Block:
    kind: str           # "heading", "item" or "text"
    text: str
    level: int = 0      # of a heading
    ticked: bool = False
    code: bool = False


def split_lines(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def normal(text):
    """The form in which texts are compared: upper and lower case, kinds of spaces and invisible letters make no difference."""
    return " ".join(unicodedata.normalize("NFKC", text.translate(INVISIBLE)).casefold().split())


def heading(line):
    """(level, text) if the line is a heading, else None."""
    match = HEADING.match(line)
    if not match:
        return None
    text = line[match.end():].strip()
    bare = text.rstrip("#")
    if bare != text and (not bare or bare[-1] in " \t"):
        text = bare.rstrip()
    return len(match[1]), text


def says_something(line):
    """True if the line holds a word or a number of its own, not only markup, a placeholder or invisible letters."""
    text = normal(EMPTY_TAG.sub(" ", html.unescape(line)))
    return any(c.isalnum() for c in text) and text.strip(" _*~`-.") not in PLACEHOLDERS


def _comment_starts(line):
    """The places where a comment opens, outside of `code`."""
    if "<!--" not in line:
        return []
    marks = [(m.start(), m.end()) for m in re.finditer("`+", line)]
    by_length = {}
    for start, end in marks:
        by_length.setdefault(end - start, []).append(start)
    spans, at = [], 0
    for start, end in marks:
        if start < at:
            continue
        same = by_length[end - start]
        following = bisect.bisect_right(same, start)
        if following < len(same):
            at = same[following] + end - start
            spans.append((start, at))
    starts = [m.start() for m in re.finditer("<!--", line)]
    ends = [end for _, end in spans]
    result = []
    for start in starts:
        n = bisect.bisect_right(ends, start)
        if n == len(spans) or start < spans[n][0]:
            result.append(start)
    return result


def visible(text, labels=None):
    """Yields (line, is code) without comments and without the marks of code blocks.

    `labels` are the field names of an issue form, for the text of an issue. GitHub writes the answers one after the other, so a
    log with an open ``` or <!-- in one answer must not swallow the next fields: a line that names a field ends the code block
    before it, and a comment that never ends is plain text."""
    lines = split_lines(text)
    count = len(lines)
    close, blank = [count] * (count + 1), [count] * (count + 1)
    for n in range(count - 1, -1, -1):
        close[n] = n if "-->" in lines[n] else close[n + 1]
        blank[n] = n if not lines[n].strip() else blank[n + 1]
    fence, in_list, after_blank = None, False, True
    n = 0
    while n < count:
        line = lines[n]
        n += 1
        if fence and labels and (found := heading(line)) and normal(found[1]) in labels:
            fence = None
        if fence:
            stripped = line.strip()
            if len(stripped) >= fence[1] and not stripped.strip(fence[0]):
                fence = None
            else:
                yield line, True
            continue
        if after_blank and not in_list and line.startswith(("    ", "\t")) and line.strip():
            yield line, True
            continue
        match = FENCE.match(line)
        if match and not (match[1][0] == "`" and "`" in match[2]):
            fence = match[1][0], len(match[1])
            after_blank = False
            continue
        if not line.strip():
            after_blank = True
            yield "", False
            continue
        kept, at, hidden, leading = [], 0, False, True
        starts = _comment_starts(line)
        while starts:
            position = starts[0]
            leading = leading and not line[at:position].strip()
            end = line.find("-->", position + 4)
            if end < 0:
                last = close[n]
                if last == count:
                    if labels or not leading:
                        break
                    return
                if not leading and blank[n] < last:
                    break
                kept.append(line[at:position])
                line, n, hidden = lines[last], last + 1, True
                at = line.find("-->") + 3
                starts = [s for s in _comment_starts(line) if s >= at]
                continue
            kept.append(line[at:position])
            at = end + 3
            hidden = True
            starts = starts[bisect.bisect_left(starts, at):]
        kept.append(line[at:])
        line = "".join(kept)
        if hidden and not line.strip():
            continue
        if BULLET.match(line):
            in_list = True
        elif after_blank and not line.startswith((" ", "\t")):
            in_list = False
        after_blank = False
        yield line, False


def blocks(text, labels=None):
    result, pieces, item, more = [], [], None, []
    for line, code in visible(text, labels):
        if code:
            result.append(Block("text", line, code=True))
            item = None
        elif not line.strip():
            item = None
        elif found := heading(line):
            result.append(Block("heading", found[1], level=found[0]))
            item = None
        elif match := ITEM.match(line):
            item, more = Block("item", "", ticked=bool(match[1])), [match[2]]
            result.append(item)
            pieces.append((item, more))
        else:
            if BULLET.match(line):
                item = None
            if item:
                more.append(line)
            if not item or not line.startswith((" ", "\t")):
                result.append(Block("text", line))
    for block, lines in pieces:
        block.text = "\n".join(lines)
    return result
