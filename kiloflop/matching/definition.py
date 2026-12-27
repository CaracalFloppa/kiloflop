"""Finding a function in the text of a source, to put another version in its place."""
from __future__ import annotations

import re
from dataclasses import dataclass

from kiloflop.checks.text import without_comments
from kiloflop.errors import UserError


@dataclass(frozen=True)
class Definition:
    """Where a function stands in a text: from its first word to behind its last brace."""
    start: int
    body: int                           # the first brace
    end: int


def find_definition(text: str, name: str, like: str | None = None) -> Definition:
    """`name` is as in the source, `Chicken::lay`. In a namespace or a class the last word of it is enough. Of several
    with this name it is the one that starts like the function in the text `like`."""
    code = without_comments(text)
    words = name.split("::")
    for count in range(len(words), 0, -1):
        pattern = r"\s*::\s*".join(re.escape(word) for word in words[-count:])
        found = [each for start in re.finditer(rf"(?<![\w:~.>]){pattern}\s*(?=\()", code)
                 if (each := definition_at(code, start))]
        if len(found) > 1 and like is not None:
            wanted = heading(like, find_definition(like, name))
            found = [each for each in found if heading(text, each) == wanted] or found
        if len(found) == 1:
            return found[0]
        if found:
            raise UserError(f"The source defines {len(found)} functions with the name {name}.",
                            "Write the one you mean into a file, with its first line as in the source, and give that "
                            "to `kiloflop match try`.")
    raise UserError(f"The source has no function {name}.", "Is it written by a macro, or is it from a header?")


def heading(text: str, place: Definition) -> str:
    """What stands before the function's body, however it is laid out."""
    return "".join(without_comments(text)[place.start:place.body].split())


def definition_at(code: str, name: re.Match[str]) -> Definition | None:
    """The definition whose name this is, or None if it is a call or a declaration."""
    end = closing(code, name.end())
    if end is None:
        return None
    after = re.compile(r"\s*(?:const\b|throw\s*\(\s*\)|\s)*").match(code, end).end()
    if code[after:after + 1] == ":":                        # a constructor gives its members their values first
        after = behind_members(code, after + 1)
    if after is None or code[after:after + 1] != "{":
        return None
    last = closing(code, after)
    if last is None:
        return None
    before = max(code.rfind(mark, 0, name.start()) for mark in ";{}")
    lines = re.compile(r"(?:\s|#(?:\\\n|[^\n])*\n)*")       # an #include or #define ends with its line
    start = lines.match(code, before + 1).end()
    for directive in re.finditer(r"^[ \t]*#(?:\\\n|[^\n])*\n\s*", code[start:name.start()], re.M):
        start = max(start, start + directive.end())
    return Definition(start, after, last)


def behind_members(code: str, position: int) -> int | None:
    member = re.compile(r"\s*[\w:<>, ]+?\s*(?=[({])")
    while found := member.match(code, position):
        position = closing(code, found.end())
        if position is None:
            return None
        position = re.compile(r"\s*").match(code, position).end()
        if code[position:position + 1] != ",":
            return position
        position += 1
    return None


def closing(code: str, opening: int) -> int | None:
    """The place behind the bracket that closes the one at `opening`."""
    depth = 0
    for mark in re.compile(r"[(){}\[\]]").finditer(code, opening):
        depth += 1 if mark[0] in "([{" else -1
        if depth == 0:
            return mark.end()
    return None
