"""Write a document as YAML that is pleasant to read and to edit: a row of plain values on one line, as in a table, and
everything larger in indented blocks. List items can have a comment, such as their index. `yaml.safe_load` reads the
document back, without the comments.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

WITHOUT_QUOTES = re.compile(r"[A-Za-z_](?:[A-Za-z0-9_. \-]*[A-Za-z0-9_.])?")
OTHER_MEANING = {"y", "n", "yes", "no", "on", "off", "true", "false", "null"}      # to YAML, these are no text
VALUE_WIDTH, ROW_WIDTH = 116, 200       # how long a line may get with a key's value, and with a list's item


@dataclass
class Note:
    """A list item with a comment."""
    value: object
    comment: str


def dump(doc: dict, header: str = "") -> str:
    """The text of `doc`, after `header` as a comment."""
    comments = [f"# {line}".rstrip() for line in header.splitlines()]
    return "\n".join(comments + block(doc, 0)) + "\n"


def strip_notes(value: object) -> object:
    """The document without its notes, as it is when the YAML has been read back."""
    if isinstance(value, Note):
        return strip_notes(value.value)
    if isinstance(value, list):
        return [strip_notes(item) for item in value]
    if isinstance(value, dict):
        return {key: strip_notes(item) for key, item in value.items()}
    return value


def block(value: object, indent: int) -> list[str]:
    """The lines of a value, each with `indent` spaces before it."""
    before = " " * indent
    lines = []
    if isinstance(value, dict):
        for key, item in value.items():
            line = one_line(item)
            if line is not None and (is_plain(item) or not item or
                                     indent + len(str(key)) + len(line) + 2 <= VALUE_WIDTH):
                lines.append(f"{before}{plain(key)}: {line}")
            else:
                lines += [f"{before}{plain(key)}:", *block(item, indent + 2)]
    elif isinstance(value, list):
        for item in value:
            comment = ""
            if isinstance(item, Note):
                item, comment = item.value, f"# {item.comment}" if item.comment else ""
            line = one_line(item)
            if line is not None and (is_plain(item) or indent + len(line) + 2 <= ROW_WIDTH):
                lines.append(f"{before}- {line}" + (f"  {comment}" if comment else ""))
            else:
                first, *others = block(item, indent + 2)
                lines += [before + comment] if comment else []
                lines += [f"{before}- {first.lstrip()}", *others]
    else:
        lines.append(before + plain(value))
    return lines


def one_line(value: object, depth: int = 0) -> str | None:
    """A value as it is within a line, or None if it is too deep for one: a row may have lists in it, but no more."""
    if is_plain(value):
        return plain(value)
    if depth == 2 or isinstance(value, Note):
        return None
    texts = [one_line(item, depth + 1) for item in (value.values() if isinstance(value, dict) else value)]
    if None in texts:
        return None
    if isinstance(value, dict):
        return "{" + ", ".join(f"{plain(key)}: {text}" for key, text in zip(value, texts, strict=True)) + "}"
    return "[" + ", ".join(texts) + "]"


def is_plain(value: object) -> bool:
    return value is None or isinstance(value, (bool, int, str))


def plain(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if isinstance(value, int) or WITHOUT_QUOTES.fullmatch(text) and text.lower() not in OTHER_MEANING:
        return text
    return f'"{"".join(map(quoted, text))}"'


def quoted(letter: str) -> str:
    """A letter as it is within quotes. Japanese stays as it is, and what can't be seen becomes a code."""
    if letter in '"\\':
        return f"\\{letter}"
    if " " <= letter <= "~" or "\xa0" <= letter <= "\ud7ff" or "\ue000" <= letter <= "\ufffd":
        return letter
    return json.dumps(letter)[1:-1] if letter <= "\uffff" else f"\\U{ord(letter):08x}"
