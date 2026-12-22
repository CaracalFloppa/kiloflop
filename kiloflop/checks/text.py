"""What several checks need to read the text of a source."""
from __future__ import annotations

import re

COMMENT = r"//[^\n]*|/\*.*?\*/"
LITERAL = r'"(?:\\.|[^"\\\n])*"|' + r"'(?:\\.|[^'\\\n])*'"


def without_comments(source: str) -> str:
    """The code alone, with spaces for every comment and literal: a place in it is the same place in the source."""
    return re.sub(f"{LITERAL}|{COMMENT}", lambda found: re.sub(r"[^\n]", " ", found[0]), source, flags=re.S)


def line_of(text: str, position: int) -> int:
    return text.count("\n", 0, position) + 1


def is_excepted(lines: list[str], number: int, mark: str) -> bool:
    """Whether line `number`, or the comment right above it, has `mark` with a reason: `// source-ok: the reason`."""
    first = number - 1
    if first and lines[first - 1].rstrip().endswith("*/"):
        first -= 1
        while first and "/*" not in lines[first]:
            first -= 1
    while first and re.match(r"\s*(//|#)", lines[first - 1]):
        first -= 1
    return any(re.search(rf"\b{mark}: *\S", line) for line in lines[first:number])
