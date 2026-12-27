"""How far a function is from the ROM's, by the kind of each difference.

A percentage hides what to do next. A function whose instructions are all right but for their registers needs another
order of declarations, and one with a wrong number needs another number. So each instruction that differs counts as one
of these, the first that fits:

    instructions    another one, one too many or one too few
    order           the right one, but earlier or later
    names           the same one, for another function or variable
    numbers         the same one with another number
    stack           the same one for another place on the stack
    registers       the same one in other registers
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

KINDS = ("instructions", "order", "names", "numbers", "stack", "registers")
REGISTER = re.compile(r"\b(?:r\d+|sb|sl|fp|ip|lr)\b")
STACK_PLACE = re.compile(r"(\bsp, )#-?\w+")
NUMBER = re.compile(r"#-?\w+|\b0x[0-9a-f]+\b")


@dataclass(frozen=True)
class Score:
    """How many instructions differ in each way."""
    counts: tuple[int, ...]

    @property
    def total(self) -> int:
        return sum(self.counts)

    @property
    def order(self) -> tuple[int, ...]:
        """To sort by: the fewest first, and of two with as many the one whose differences are easier to repair."""
        return self.total, *self.counts

    def __str__(self) -> str:
        found = [f"{count} {kind}" for kind, count in zip(KINDS, self.counts, strict=True) if count]
        return ", ".join(found) or "matches"


def score(original: dict, yours: dict) -> Score:
    different = rows(original, yours)
    counts = Counter(kind_of(left, right) for left, right in different)
    missing, added = (Counter(without_registers(row[side]) for row in different if row[side] and not row[1 - side])
                      for side in (0, 1))
    counts["order"] = 2 * (missing & added).total()
    counts["instructions"] -= counts["order"]
    return Score(tuple(counts[kind] for kind in KINDS))


def rows(original: dict, yours: dict) -> list[tuple[str, str]]:
    """The two texts of each row that differs. One is empty where the other side has an instruction more."""
    pairs = zip(original["instructions"], yours["instructions"], strict=True)
    return [(text_of(left), text_of(right)) for left, right in pairs if "diff_kind" in left or "diff_kind" in right]


def text_of(row: dict) -> str:
    return row["instruction"]["formatted"] if "instruction" in row else ""


def kind_of(original: str, yours: str) -> str:
    if original.split(" ")[0] != yours.split(" ")[0]:
        return "instructions"
    left, right = map(without_registers, (original, yours))
    if left == right:
        return "registers" if original != yours else "names"
    left, right = (STACK_PLACE.sub(r"\1#", text) for text in (left, right))
    if left == right:
        return "stack"
    left, right = (NUMBER.sub("#", text) for text in (left, right))
    return "numbers" if left == right else "names"


def without_registers(text: str) -> str:
    return REGISTER.sub("r", text)


def exchanged(original: dict, yours: dict) -> list[tuple[str, str, int]]:
    """Which register of the ROM is which of yours, where only the registers differ, and how often."""
    found = Counter()
    for left, right in rows(original, yours):
        if kind_of(left, right) == "registers":
            found.update((one, other) for one, other in
                         zip(REGISTER.findall(left), REGISTER.findall(right), strict=True) if one != other)
    return [(one, other, count) for (one, other), count in found.most_common()]
