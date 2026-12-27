"""`kiloflop match list`: the functions that have no source yet, those first that need the least.

The order is that of the work. A function whose twin has a source is nearly written. One with nothing in its way needs
only its own code. The others wait for something: tables and texts that the source has to have as well, or functions
that nobody has read yet, whose arguments are a guess.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from kiloflop.errors import UserError
from kiloflop.matching.code import instructions
from kiloflop.matching.rom import Function, Rom
from kiloflop.matching.similar import Similarity
from kiloflop.matching.tables import DATA

NEAR = 50                               # percent, from which on a similar function is worth a mention
SHOWN = 20                              # of each group


@dataclass
class Open:
    """A function without a source, and what stands in its way."""
    function: Function
    twin: Function | None
    near: tuple[Function, int] | None = None
    in_the_way: list[str] = field(default_factory=list)
    features: list[str] = field(default_factory=list)


def look_at(rom: Rom, similarity: Similarity, function: Function) -> Open:
    twin = next((twin for twin in similarity.twins(function) if not twin.is_open), None)
    found = Open(function, twin)
    if not twin:
        found.near = next(((each.function, each.share) for each in similarity.others(function)
                           if each.share >= NEAR and not each.function.is_open), None)
    targets = {rom.references[place] for address in range(function.address, function.end, 2)
               if (place := (function.module, address)) in rom.references}
    data = {target for target in targets if rom.section(target) in DATA and not rom.is_vtable(target)}
    private = [target for target in data if not rom.data_source(target)]
    texts = sum(map(rom.is_text, private))
    called = {target for target in targets if target in rom.functions and target != function.place}
    unread = sum(rom.functions[target].source is None for target in called)
    if len(private) > texts:
        found.in_the_way.append(counted(len(private) - texts, "table"))
    if texts:
        found.in_the_way.append(counted(texts, "text"))
    if unread:
        found.in_the_way.append(f"{unread} of the {counted(len(called), 'function')} it calls")
    code = instructions(rom, function)
    if any(step.name == "add" and step.operands[0] == "pc" for step in code):
        found.features.append("a large switch")
    if indirect := sum(step.is_call and step.goes_to is None for step in code):
        found.features.append(counted(indirect, "virtual call"))
    return found


def counted(number: int, thing: str) -> str:
    return f"{number} {thing}{'' if number == 1 else 's'}"


def show_open(rom: Rom, beside: Path | None, everything: bool) -> str:
    functions = [function for function in rom.functions.values() if function.is_open]
    if beside:
        functions = beside_source(rom, functions, rom.game.path_inside(beside))
    if not functions:
        return "Every function has a source."
    similarity = Similarity(rom)
    found = [look_at(rom, similarity, function) for function in functions]
    groups = {
        "The same code as a function that has a source": [each for each in found if each.twin],
        "Nothing in the way": [each for each in found if not each.twin and not each.in_the_way],
        "Something else is missing, too": [each for each in found if not each.twin and each.in_the_way],
    }
    lines = [f"{counted(len(found), 'function')} without a source, {sum(each.function.size for each in found):,} bytes"]
    for title, group in groups.items():
        if not group:
            continue
        group.sort(key=lambda each: (-(each.near[1] if each.near else 0), len(each.in_the_way), each.function.size))
        lines += ["", f"{title}: {len(group)}, {sum(each.function.size for each in group):,} bytes"]
        lines += [line_of(each) for each in (group if everything else group[:SHOWN])]
        if len(group) > SHOWN and not everything:
            lines.append(f"  and {len(group) - SHOWN} more: --all")
    return "\n".join(lines)


def beside_source(rom: Rom, functions: list[Function], source: str) -> list[Function]:
    """Those between the source's first function and its last, and on to the next source on each side. The original's
    files are in one piece, so these can belong to it."""
    found = set()
    for module, addresses in rom.starts.items():
        owners = [rom.functions[module, address] for address in addresses]
        own = [index for index, function in enumerate(owners) if function.source == source]
        if not own:
            continue
        first, last = own[0], own[-1]
        while first and owners[first - 1].source in (None, source):
            first -= 1
        while last + 1 < len(owners) and owners[last + 1].source in (None, source):
            last += 1
        found.update(function.place for function in owners[first:last + 1])
    if not found:
        raise UserError(f"{source} has no function in the game's config yet.")
    return [function for function in functions if function.place in found]


def line_of(each: Open) -> str:
    notes = []
    if each.twin:
        notes.append(f"as {each.twin.name} in {each.twin.source}")
    if each.function.source:
        notes.append(f"begun in {each.function.source}")
    if each.near:
        notes.append(f"{each.near[1]}% like {each.near[0].name}")
    if each.in_the_way and not each.twin:
        notes.append("needs " + ", ".join(each.in_the_way))
    notes += each.features
    where = "" if each.function.module == "main" else f"{each.function.module}:"
    return f"  {where}0x{each.function.address:08x} {each.function.size:6}  {each.function.name}" + (
        f"   {'; '.join(notes)}" if notes else "")
