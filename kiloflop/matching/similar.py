"""`kiloflop match near FUNCTION`: functions of the game that are made like this one.

Twins are the same code, instruction for instruction and register for register, but for what they call and what they
read. The source of one is nearly the source of the other, so the command lists what differs between the two.

Other functions are compared by what their instructions do, without registers and numbers: how many of this function's
runs of seven instructions does the other one have, too? From about a third on, the source of the one is worth reading
before you write the other. It often has the same class, the same helper functions and the same habits.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cached_property

from kiloflop.matching.rom import Address, Function, Rom, hexadecimal, literal

RUN = 7                                 # instructions
SHORTEST_TWIN = 32                      # bytes. Smaller functions are alike by chance
TOO_COMMON = 60                         # functions. A run that more of them have says nothing
LEAST_SHARE = 25                        # percent
SHOWN = 8


@dataclass(frozen=True)
class Similar:
    function: Function
    share: int                          # percent of the runs


class Similarity:
    """All functions of the game by their shape. Nothing is worked out before it is asked for."""

    def __init__(self, rom: Rom):
        self.rom = rom

    @cached_property
    def families(self) -> dict[Address, list[Function]]:
        """Each function that has twins, with all of them, itself included."""
        groups = defaultdict(list)
        for function in self.rom.functions.values():
            if function.size >= SHORTEST_TWIN:
                groups[shape(self.rom, function)].append(function)
        return {function.place: group for group in groups.values() if len(group) > 1 for function in group}

    @cached_property
    def runs(self) -> dict[Address, set[tuple[int, ...]]]:
        return {place: runs_of(actions(self.rom, function)) for place, function in self.rom.functions.items()}

    @cached_property
    def owners(self) -> dict[tuple[int, ...], list[Address]]:
        owners = defaultdict(list)
        for place, runs in self.runs.items():
            for run in runs:
                owners[run].append(place)
        return owners

    def twins(self, function: Function) -> list[Function]:
        """Those that have a source come first."""
        family = [twin for twin in self.families.get(function.place, ()) if twin != function]
        return sorted(family, key=lambda twin: (twin.is_open, twin.place))

    def others(self, function: Function) -> list[Similar]:
        shared = Counter(place for run in self.runs[function.place] if len(self.owners[run]) <= TOO_COMMON
                         for place in self.owners[run])
        left_out = {function.place, *(twin.place for twin in self.twins(function))}
        found = [Similar(self.rom.functions[place], 100 * count // len(self.runs[function.place]))
                 for place, count in shared.items() if place not in left_out]
        return sorted((each for each in found if each.share >= LEAST_SHARE),
                      key=lambda each: (-each.share, each.function.place))


def shape(rom: Rom, function: Function) -> tuple[int | None, ...]:
    """The function's code with None for what a twin has otherwise: calls, and the constants behind the code."""
    unit = 2 if function.is_thumb else 4
    contents = rom.bytes(function.place, function.size)
    code = [int.from_bytes(contents[at:at + unit], "little") for at in range(0, len(contents), unit)]
    shape: list[int | None] = list(code)
    for index, word in enumerate(code):
        for other in constant_places(word, index, function) if function.is_thumb or word >> 28 != 15 else ():
            if 0 <= other < len(shape):
                shape[other] = None
        if (function.module, function.address + index * unit) in rom.references:
            for other in range(index, min(index + 4 // unit, len(shape))):
                shape[other] = None
    return tuple(shape)


def constant_places(word: int, index: int, function: Function) -> range:
    """Which units of the code an `ldr` at `index` reads from behind it."""
    if function.is_thumb:
        if word >> 11 != 0b01001:
            return range(0)
        here = function.address + index * 2 + 4 & ~3
        first = (here + (word & 0xFF) * 4 - function.address) // 2
        return range(first, first + 2)
    if word & 0x0F7F0000 != 0x051F0000:
        return range(0)
    first = index + 2 + (word & 0xFFF) // 4 * (1 if word >> 23 & 1 else -1)
    return range(first, first + 1)


def actions(rom: Rom, function: Function) -> list[int]:
    """What each instruction does, without its registers and numbers."""
    contents = rom.bytes(function.place, function.size)
    if function.is_thumb:
        return [int.from_bytes(contents[at:at + 2], "little") >> 9 for at in range(0, len(contents), 2)]
    words = [int.from_bytes(contents[at:at + 4], "little") for at in range(0, len(contents), 4)]
    return [word >> 24 if word >> 25 & 7 == 5 else word >> 20 for word in words]


def runs_of(actions: list[int]) -> set[tuple[int, ...]]:
    return {tuple(actions[start:start + RUN]) for start in range(len(actions) - RUN + 1)}


def differences(rom: Rom, function: Function, twin: Function) -> list[tuple[str, str]]:
    """What the function has, and what its twin has in its place, each pair once."""
    pairs = {}
    own, other = rom.bytes(function.place, function.size), rom.bytes(twin.place, twin.size)
    for offset in range(0, function.size, 2 if function.is_thumb else 4):
        here, there = ((each.module, each.address + offset) for each in (function, twin))
        targets = rom.references.get(here), rom.references.get(there)
        if any(targets):
            pair = tuple(described(rom, target, place) for target, place in zip(targets, (here, there), strict=True))
        elif here[1] % 4 or own[offset:offset + 4] == other[offset:offset + 4]:
            continue
        else:
            pair = hexadecimal(rom.word(here)), hexadecimal(rom.word(there))
        if pair[0] != pair[1] and pair != (function.name, twin.name):       # a function that calls itself
            pairs[pair] = None
    return list(pairs)


def described(rom: Rom, target: Address | None, place: Address) -> str:
    if target is None:
        return hexadecimal(rom.word(place))
    if rom.is_text(target):
        return literal(rom.text(target))
    return rom.name(target)


def show_similar(rom: Rom, function: Function) -> str:
    similarity = Similarity(rom)
    twins, others = similarity.twins(function), similarity.others(function)
    lines = [f"{function.name}, {function.size} bytes, {function.where}"]
    if twins:
        lines += ["", "The same code, but for what it calls and reads:"]
        lines += [f"  {twin.name}   0x{twin.address:08x}, {twin.where}" for twin in twins[:SHOWN]]
        if len(twins) > SHOWN:
            lines.append(f"  and {len(twins) - SHOWN} more")
        pairs = differences(rom, function, twins[0])
        if pairs:
            width = min(max(len(here) for here, _ in pairs), 48)
            lines += ["", f"  {'here':<{width}}   in {twins[0].name}"]
            lines += [f"  {here:<{width}}   {there}" for here, there in pairs]
        else:
            lines += ["", f"  Nothing differs from {twins[0].name}: two copies of an inline or template function?"]
    if others:
        lines += ["", "Much of the same, by the share of its instructions:"]
        lines += [f"  {each.share:3}%  {each.function.name}   0x{each.function.address:08x}, "
                  f"{each.function.size} bytes, {each.function.where}" for each in others[:SHOWN]]
    if not twins and not others:
        lines.append(f"Nothing in the game shares {LEAST_SHARE}% of its instructions.")
    return "\n".join(lines)
