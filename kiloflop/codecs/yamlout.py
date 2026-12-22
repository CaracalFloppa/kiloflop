"""Write a decoded file as YAML a person reads: a record of plain values on one line ({a: 1, b: 2}), nested data in
block style, and comments (a list item's index and id name) that the build ignores. Read back with yaml.safe_load.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

PLAIN = re.compile(r"[A-Za-z_](?:[A-Za-z0-9_. \-]*[A-Za-z0-9_.])?")  # no quotes needed: no ":", "#", "-" first
RESERVED = {"y", "n", "yes", "no", "on", "off", "true", "false", "null"}
FLOW_WIDTH = 116   # a mapping value written on its key's line
RECORD_WIDTH = 200  # a list item written on one line (a table row)


@dataclass
class Note:
    """A list item with a comment: `- item  # comment` (on its own line above a block item)."""

    value: object
    comment: str


def scalar(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    if PLAIN.fullmatch(text) and text.lower() not in RESERVED:
        return text
    return quote(text)


def quote(text: str) -> str:
    """`text` as a YAML double-quoted scalar: printable characters as they are (Japanese text stays readable), the
    others (controls, C1 bytes read as Latin-1) as escapes."""
    out = []
    for ch in text:
        c = ord(ch)
        if ch in '"\\':
            out.append("\\" + ch)
        elif 0x20 <= c <= 0x7E or 0xA0 <= c <= 0xD7FF or 0xE000 <= c <= 0xFFFD:
            out.append(ch)
        else:
            out.append(json.dumps(ch)[1:-1] if c < 0x10000 else f"\\U{c:08x}")
    return '"' + "".join(out) + '"'


def is_scalar(value) -> bool:
    return value is None or isinstance(value, (bool, int, str))


def simple(value) -> bool:
    """A scalar, or a list or mapping of scalars: written inside a one-line record."""
    if is_scalar(value):
        return True
    if isinstance(value, list):
        return all(is_scalar(v) for v in value)
    if isinstance(value, dict):
        return all(is_scalar(v) for v in value.values())
    return False


def flow(value) -> str | None:
    """`value` on one line when it is a scalar or a list or mapping of simple values, else None."""
    if is_scalar(value):
        return scalar(value)
    if isinstance(value, list) and all(simple(v) for v in value):
        return "[" + ", ".join(flow(v) for v in value) + "]"
    if isinstance(value, dict) and all(simple(v) for v in value.values()):
        return "{" + ", ".join(f"{scalar(k)}: {flow(v)}" for k, v in value.items()) + "}"
    return None


def emit(value, indent: int = 0) -> list[str]:
    pad = " " * indent
    lines: list[str] = []
    if isinstance(value, dict):
        for k, v in value.items():
            one = flow(v)
            if one is not None and (is_scalar(v) or not v or len(pad) + len(str(k)) + len(one) + 2 <= FLOW_WIDTH):
                lines.append(f"{pad}{scalar(k)}: {one}")
            else:
                lines.append(f"{pad}{scalar(k)}:")
                lines += emit(v, indent + 2)
        return lines
    if isinstance(value, list):
        for item in value:
            comment = ""
            if isinstance(item, Note):
                item, comment = item.value, item.comment
            one = flow(item)
            if one is not None and (is_scalar(item) or len(pad) + len(one) + 2 <= RECORD_WIDTH):
                lines.append(f"{pad}- {one}" + (f"  # {comment}" if comment else ""))
                continue
            if comment:
                lines.append(f"{pad}# {comment}")
            sub = emit(item, indent + 2)
            lines.append(f"{pad}- {sub[0].lstrip()}")
            lines += sub[1:]
        return lines
    return [pad + scalar(value)]


def dump(doc: dict, header: str = "") -> str:
    """The YAML text of `doc`, after `header`'s lines as comments."""
    lines = [f"# {line}".rstrip() for line in header.splitlines()]
    return "\n".join(lines + emit(doc)) + "\n"


def strip_notes(value):
    """`value` without its Note wrappers: what the YAML text reads back as."""
    if isinstance(value, Note):
        return strip_notes(value.value)
    if isinstance(value, list):
        return [strip_notes(v) for v in value]
    if isinstance(value, dict):
        return {k: strip_notes(v) for k, v in value.items()}
    return value
