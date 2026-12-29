"""Does the game still work when its code and data move?

The linker writes an address wherever the code uses a name. An address that is written as a number stays the same when
what was there moves, and then leads to something else. The game matches and plays, until somebody makes a function
longer. So this check looks for them in the project's own code, and in every object that is linked, libraries and the
parts cut from the ROM included.

Most numbers that could be an address are none: colors, tables of small numbers, a hash's constants. The check only
takes a number that the linker has no part in, and that is one of these:

- In the project's own code: a number written with all the digits of an address, `0x02123456`.
- Next to a function's instructions, where the compiler puts numbers that don't fit into one: the start of a function,
  or a place in a variable. There are few numbers there, and an address into the middle of a function is of no use.
- In data: relocs.txt says that the ROM has an address in this place, or the data is new and the number is the start of
  a function or variable. A number in the game's own data that relocs.txt doesn't know is only `unsure`, for which
  `kiloflop shift` shows it and this check doesn't.

It looks for two more things that only work while nothing moves: a jump from one object into another that the linker
doesn't know of, and the use of an overlay's name in another one that takes its place in memory. Such a name has the
right address, but belongs to something else that was there.

Hardware, the memory that both CPUs share and the second CPU's own have fixed addresses, and so do the starts of the
main memory and of the fast memories. A number for one of these is right. They are not where the linker puts things, so
the check never asks about them.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property

from kiloflop.build.place import linked_files
from kiloflop.checks import Report
from kiloflop.checks.symbols import signed
from kiloflop.checks.text import line_of, without_comments
from kiloflop.checks.tree import Tree, path_in
from kiloflop.formats.dsd import DsdSymbol, Module, read_delinks, read_references, read_symbols
from kiloflop.formats.elf import SHF_EXECUTE, Binding, ObjectFile, Section, Symbol, SymbolKind
from kiloflop.game import GAME_FILE, FixedAddress, Game

# Where the linker puts things: the fast memory for code, and main memory up to the part that only a developer's DS has.
FAST_MEMORY, MAIN_MEMORY, END_OF_MEMORY = 0x01FF8000, 0x02000000, 0x023E0000
WRITTEN = re.compile(r"\b0x0?([12][0-9A-Fa-f]{6})(?=[uUlL]*\b)")
USE_THE_NAME = "Use the name of what is there, or its own if the game has none yet"


@dataclass(frozen=True)
class Found:
    file: str
    holder: str                         # the function or variable that has it, or the line of a source
    address: int
    text: str
    sure: bool = True


@dataclass(frozen=True)
class Place:
    """A module's function or variable."""
    module: str
    symbol: DsdSymbol
    end: int


class Original:
    """Where everything is in the original game."""

    def __init__(self, modules: list[Module], start_function: str):
        self.places: list[Place] = []
        self.ranges: dict[str, tuple[int, int]] = {}
        self.references: dict[str, set[int]] = {}
        for module in modules:
            areas = read_delinks(module.delinks)[0]
            self.ranges[module.name] = min(area.start for area in areas), max(area.end for area in areas)
            symbols = sorted((symbol for symbol in read_symbols(module.symbols) if not symbol.is_label),
                             key=lambda symbol: symbol.address)
            for index, symbol in enumerate(symbols):
                following = symbols[index + 1].address if index + 1 < len(symbols) else self.ranges[module.name][1]
                end = symbol.address + symbol.size if symbol.size else following
                self.places.append(Place(module.name, symbol, end))
            self.references[module.name] = {each.address for each in read_references(module.relocations)
                                            if each.kind == "load"}
        # The ROM's header names the address of the start function, and in front of it can be random bytes.
        self.start = next((place.symbol.address for place in self.places if place.symbol.name == start_function), 0)
        self.fixed = {start for name, (start, _) in self.ranges.items() if not name.startswith("ov")}

    @cached_property
    def starts(self) -> dict[int, Place]:
        """By the number that stands for it: the address of a Thumb function is odd."""
        return {place.symbol.address | place.symbol.is_thumb: place for place in reversed(self.places)
                if place.symbol.address not in self.fixed}

    @cached_property
    def variables(self) -> dict[str, tuple[list[int], list[Place]]]:
        found: dict[str, list[Place]] = {name: [] for name in self.ranges}
        for place in self.places:
            if not place.symbol.is_function:
                found[place.module].append(place)
        return {name: ([place.symbol.address for place in places], places) for name, places in found.items()}

    @cached_property
    def addresses(self) -> dict[str, dict[str, int]]:
        """Of the names that a module has once."""
        count = Counter((place.module, place.symbol.name) for place in self.places)
        found: dict[str, dict[str, int]] = {name: {} for name in self.ranges}
        for place in self.places:
            if count[place.module, place.symbol.name] == 1:
                found[place.module][place.symbol.name] = place.symbol.address
        return found

    def address_of(self, module: str, holder: Symbol | None, offset: int) -> int | None:
        """Where a place of an object is in the original, by the function or variable that it is in."""
        start = self.addresses.get(module, {}).get(holder.name) if holder else None
        return None if start is None else start + offset - holder.offset

    def in_a_module(self, address: int) -> bool:
        return any(start <= address < end for start, end in self.ranges.values())

    def may_be_address(self, number: int) -> bool:
        return self.in_a_module(number) and number not in self.fixed

    def variable_around(self, number: int) -> Place | None:
        """The variable that has this place inside."""
        for starts, places in self.variables.values():
            index = bisect_right(starts, number) - 1
            if index >= 0 and number < places[index].end:
                return places[index]
        return None

    def share_memory(self, first: str, second: str) -> bool:
        """Whether two modules can't be in memory at the same time."""
        (start, end), (other_start, other_end) = self.ranges[first], self.ranges[second]
        return first != second and start < other_end and other_start < end


# ------------------------------------------------------------------------------------------------- in what is linked

def find_in_objects(game: Game) -> list[Found]:
    """All addresses in the objects of the game that the linker doesn't know of."""
    original = Original(game.modules, game.start_function)
    folder = game.build / "link"
    files = {file.object_path: file for file in linked_files(game.modules)}
    objects = []
    for path in objects_of(game):
        file = files.get(path) or files.get(path.removeprefix("delinks/"))
        objects.append((file.entry.source if file and file.entry.complete else path,
                        file.module.name if file else module_of_gap(path, original), ObjectFile.read(folder / path)))
    modules = {symbol.name: module for _, module, made in objects for symbol in made.symbols
               if symbol.section and symbol.binding != Binding.LOCAL}
    return [found for file, module, made in objects
            for found in (*numbers(original, file, module, made), *lost_jumps(original, file, module, made),
                          *wrong_overlays(original, file, module, made, modules))]


def objects_of(game: Game) -> list[str]:
    return (game.build / "link" / "objects.txt").read_text(encoding="utf-8").splitlines()


def module_of_gap(path: str, original: Original) -> str:
    """dsd calls what no source claims `_dsd_gap@ov002_12.o`."""
    name = re.search(r"@(\w+?)_\d+\.o$", path)
    return name[1] if name and name[1] in original.ranges else ""


def numbers(original: Original, file: str, module: str, made: ObjectFile) -> Iterator[Found]:
    for symbol in made.symbols:
        if symbol.reserved_index and symbol.kind != SymbolKind.FILE and original.may_be_address(symbol.offset):
            yield Found(file, symbol.name, symbol.offset, f"is 0x{symbol.offset:08x}, a number. {USE_THE_NAME}")
    for section in made.sections:
        if not section.is_loaded or not section.data:
            continue
        known = {relocation.offset & ~3 for relocation in section.relocations}
        kinds = Kinds(made, section)
        words = memoryview(section.data[:len(section.data) & ~3]).cast("I")     # both the DS and the PC: lowest first
        for index, number in enumerate(words):
            if index * 4 in known or not original.may_be_address(number):
                continue
            kind = kinds.at(index * 4)
            if kind == "code":
                continue
            holder = holder_of(made, section, index * 4)
            place = original.address_of(module, holder, index * 4)
            start = original.starts.get(number)
            # What the CPU wants to know about a part of memory is the address of its start with some of the lowest bits
            # set. Hardly any variable has a field in an odd place that somebody would write as a number.
            if number % 2 and not start or place is not None and module == "main" and place < original.start:
                continue
            in_rom = place is not None and place in original.references[module]
            target = start or original.variable_around(number)
            if in_rom or target and (start or kind == "numbers"):
                sure = in_rom or kind == "numbers" or place is None
                where = (f"the address of {target.symbol.name}" if start else
                         f"an address inside {target.symbol.name}" if target else "an address")
                text = f"has the number 0x{number:08x}, {where}"
                if sure:
                    text += f". {USE_THE_NAME}"
                if in_rom:
                    text += f". If it is no address, take the line from:0x{place:08x} out of relocs.txt"
                yield Found(file, holder.name if holder else section.name, number, text, sure)


class Kinds:
    """What is in the parts of a section: `code`, `numbers` among the code, or `data`."""

    def __init__(self, made: ObjectFile, section: Section):
        self.is_code = bool(section.flags & SHF_EXECUTE)
        self.marks = sorted((symbol.offset, symbol.name[1]) for symbol in made.symbols
                            if symbol.section is section and symbol.is_mapping) if self.is_code else []

    def mark(self, offset: int) -> str:
        index = bisect_right(self.marks, (offset, "z")) - 1
        return self.marks[index][1] if index >= 0 else ""

    def at(self, offset: int) -> str:
        return ("numbers" if self.mark(offset) == "d" else "code") if self.is_code else "data"


def holder_of(made: ObjectFile, section: Section, offset: int) -> Symbol | None:
    """The function or variable that a place is in."""
    return max((symbol for symbol in made.symbols if symbol.section is section and symbol.is_named
                and symbol.offset <= offset),
               key=lambda symbol: (symbol.offset, symbol.kind != SymbolKind.NONE), default=None)


def lost_jumps(original: Original, file: str, module: str, made: ObjectFile) -> Iterator[Found]:
    """Jumps and calls that leave their section without the linker knowing. Within it, all moves together. One that
    leads to nowhere is no jump: a ROM can have random bytes in front of the program's start."""
    for section in made.sections:
        if not section.flags & SHF_EXECUTE or not section.data:
            continue
        known, kinds = {relocation.offset for relocation in section.relocations}, Kinds(made, section)
        for offset, target in jumps(section.data, kinds):
            if offset not in known and not 0 <= target < section.size:
                holder = holder_of(made, section, offset)
                place = original.address_of(module, holder, offset)
                if place is not None and not original.in_a_module(place + target - offset):
                    continue
                yield Found(file, holder.name if holder else section.name, 0,
                            f"jumps {target - offset:+#x} bytes from offset 0x{offset:x} of its object, to something "
                            "in another one. Add the line for it to relocs.txt")


def jumps(code: bytes, kinds: Kinds) -> Iterator[tuple[int, int]]:
    """Every jump of ARM code, `b` and `bl`, and every call of Thumb code, with the place it leads to."""
    for index, word in enumerate(memoryview(code[:len(code) & ~3]).cast("I")):
        if word >> 25 & 7 == 5 and word >> 28 != 15 and kinds.mark(index * 4) == "a":
            yield index * 4, index * 4 + 8 + signed(word, 24) * 4
    halves = memoryview(code[:len(code) & ~1]).cast("H")
    for index, (first, second) in enumerate(zip(halves, halves[1:], strict=False)):
        if first >> 11 == 0b11110 and second >> 11 == 0b11111 and kinds.mark(index * 2) == "t":
            yield index * 2, index * 2 + 4 + signed(first << 11 | second & 0x7FF, 22) * 2


def wrong_overlays(original: Original, file: str, module: str, made: ObjectFile, modules: dict[str, str]
                   ) -> Iterator[Found]:
    """Names of an overlay that is never in memory together with the module that uses them."""
    told = set()
    for section in made.sections:
        for relocation in section.relocations:
            name = relocation.symbol.name
            other = module if relocation.symbol.section else modules.get(name)
            if module and other and original.share_memory(module, other) and name not in told:
                told.add(name)
                holder = holder_of(made, section, relocation.offset)
                yield Found(file, holder.name if holder else section.name, 0,
                            f"uses {name} of {other}, but it is in {module}, which takes the place of {other} "
                            "in memory. Use what is at the same address in another module, and correct the line in "
                            "relocs.txt")


# ------------------------------------------------------------------------------------------------- in the own sources

def find_in_sources(tree: Tree) -> list[Found]:
    found = {}
    for path in tree.own_code():
        text = without_comments(tree.read(path))
        for match in WRITTEN.finditer(text):
            address = int(match[1], 16)
            if FAST_MEMORY < address < END_OF_MEMORY and address != MAIN_MEMORY:
                line = str(line_of(text, match.start()))
                found[path, line, address] = Found(path, line, address,
                                                   f"the address {match[0]} as a number. {USE_THE_NAME}")
    return list(found.values())


# -------------------------------------------------------------------------------------------------- what comes of it

def find(tree: Tree) -> tuple[list[Found], list[Found], list[FixedAddress]]:
    """What is wrong, what may be, and the exceptions that are for nothing."""
    written = find_in_sources(tree)
    numbers = {each.address for each in written}
    linked = find_in_objects(tree.game) if tree.game.has_rom else []
    linked = [each for each in linked if not each.address or each.address not in numbers]
    found, used = [], set()
    for each in dict.fromkeys((*written, *linked)):
        rules = [rule for rule in tree.game.checks.fixed_addresses if rule.address == each.address
                 and rule.place in (each.file, each.holder)]
        used.update(rules)
        if not rules:
            found.append(each)
    return ([each for each in found if each.sure], [each for each in found if not each.sure],
            [rule for rule in tree.game.checks.fixed_addresses if rule not in used])


def line_about(found: Found) -> str:
    return f"{found.file}:{' ' * (not found.holder.isdigit())}{found.holder}" \
           f"{':' * found.holder.isdigit()} {found.text}"


def check(tree: Tree) -> Report:
    game = tree.game
    for module in game.modules:
        tree.seen |= {path_in(game, path) for path in (module.delinks, module.symbols, module.relocations)}
    wrong, _, unused = find(tree)
    problems = [line_about(each) for each in wrong]
    if game.has_rom and not game.other_versions:        # what one version has no use for can be for another
        problems += [f"{GAME_FILE}: nothing in {rule.place} has the number 0x{rule.address:08x} any more. Take the "
                     "[[checks.fixed_address]] out" for rule in unused]
    if not game.has_rom:
        count = len(tree.own_code())
        return Report(count, f"{count} sources and headers. What is linked needs your ROM", problems)
    count = len(objects_of(game))
    return Report(count, f"{count} objects" + ("" if problems else ", and no address is a number"), problems)
