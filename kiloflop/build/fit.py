"""Step 3 of the build: make the objects the linker takes from the one the compiler wrote.

The rule: each part of a compiled object goes to the address the game's config gives it, takes the name it has there,
and is left out if the config gives it none and nothing that is kept uses it.

The object that comes out holds no addresses, only its parts in the right order. The linker puts all objects one after
the other, in the order of their addresses. So a part is where it belongs when all that is before it has the right size.

A function or variable you add to the game's code has no address in the config yet. It is kept, right after what comes
before it in the source, and all that follows it moves. One that is `static` is kept if something uses it. Library files
leave out everything new that nothing uses, because libraries hold much that the game never used.

Three things make this step necessary:
- The original linker dropped code and data the game never uses.
- Several files can hold a copy of the same inline function or vtable, and the linker kept one.
- One source file can end up in several places, such as main memory and the fast ITCM. It then becomes several
  objects.

The compiler puts each function and each variable in a section of its own, so a section is what gets placed, named or
left out here. What the config says about a source comes as its plan: place.py shows one.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from kiloflop.errors import run
from kiloflop.formats.elf import (
    SHF_EXECUTE,
    Binding,
    ObjectFile,
    Relocation,
    Section,
    Symbol,
    SymbolKind,
    is_numbered,
    write_object,
)

BINDINGS = {"local": Binding.LOCAL, "global": Binding.GLOBAL, "weak": Binding.ANY}
CODE = ".text"
RUN_AT_START = (".init", ".ctor")       # static constructors and the table that lists them: nothing refers to them


@dataclass(eq=False)
class PlannedRange:
    """Addresses the config gives this source in one of its objects."""
    object_path: str
    module: str
    kind: str                           # the section name the compiler uses: .text, .rodata, .dtcm, ...
    linked_as: str                      # the section name the linker script uses: .text, .rodata.first, ...
    start: int = 0
    end: int = 0
    # What symbols.txt calls the things here, name -> (address, scope), and its names for places inside them.
    names: dict[str, tuple[int, str]] = field(default_factory=dict)
    labels: dict[str, int] = field(default_factory=dict)


@dataclass(eq=False)
class Place:
    """Where a section goes."""
    range: PlannedRange
    address: int | None                 # in the original, or None for a function the config doesn't have


class Fitter:
    """The work for one source. `names_elsewhere` has the names of which the game may use another copy than this
    source's: place.py says which those are."""

    def __init__(self, source: str, compiled: ObjectFile, plan: dict, names_elsewhere: set[str]):
        self.file_name = PurePosixPath(source).stem
        self.compiled = compiled
        self.plan = plan
        self.names_elsewhere = names_elsewhere
        self.ranges = [read_range(part, area) for part in plan["objects"] for area in part["ranges"]]
        self.symbols_in: dict[Section, list[Symbol]] = {section: [] for section in compiled.sections}
        for symbol in compiled.symbols:
            if symbol.section:
                self.symbols_in[symbol.section].append(symbol)
        self.places = self.place_everything()

    # ------------------------------------------------------------------------------------------- where things go

    def place_everything(self) -> dict[Section, Place]:
        """Say where each section goes. One that is missing from the result is left out of the game."""
        named = {section: place for section in self.compiled.sections if (place := self.named_place(section))}
        kept = self.with_everything_used([section for section in self.compiled.sections
                                          if section in named or self.plan["keep_new"] and self.is_new(section)])
        places = {}
        # A new function goes in the range of the function before it. The first one starts in the source's first range.
        code_range = next((area for area in self.ranges if area.kind == CODE), None) or self.room_for_new(CODE)
        for section in kept:
            if kind_of(section) == CODE:
                places[section] = named.get(section) or Place(code_range, None)
                code_range = places[section].range
        for kind in dict.fromkeys(kind_of(section) for section in kept):
            if kind != CODE:
                places.update(self.place_data([section for section in kept if kind_of(section) == kind], kind))
        return places

    def named_place(self, section: Section) -> Place | None:
        """The place of a section that holds something the config names."""
        for symbol in self.symbols_in[section]:
            if symbol.is_named and not is_numbered(symbol.name):
                for name in self.spellings(symbol):
                    for area in self.ranges:
                        if area.kind == kind_of(section) and name in area.names:
                            return Place(area, area.names[name][0] - symbol.offset)
        return None

    def spellings(self, symbol: Symbol) -> tuple[str, str, str]:
        """The names symbols.txt may use. A module can hold two things of one name, so a copy of a shared function
        may be written `name@file`, and a static one `file$name`."""
        return symbol.name, f"{symbol.name}@{self.file_name}", f"{self.file_name}${symbol.name}"

    def is_new(self, section: Section) -> bool:
        """Whether the section holds something another file could use and the config does not know."""
        return section.is_loaded and any(
            symbol.is_named and symbol.binding == Binding.GLOBAL and not self.is_spare_constructor(symbol.name)
            for symbol in self.symbols_in[section])

    def is_spare_constructor(self, name: str) -> bool:
        """The compiler writes each constructor and destructor twice: for a whole object (C1, D1) and for the base
        part of a larger one (C2, D2). Mostly the game uses one of the two."""
        twin = re.sub(r"([CD])([12])E", lambda kind: f"{kind[1]}{3 - int(kind[2])}E", name)
        twin_is_used = any(twin in area.names for area in self.ranges)
        return twin != name and (twin_is_used or re.search("[CD]2E", name) is not None)

    def with_everything_used(self, sections: list[Section]) -> list[Section]:
        """These sections and all they refer to, directly or not, in the order the compiler wrote them. Start-up
        sections are not among them: they have a place of their own, and `write` takes care of them."""
        kept, waiting = set(sections), list(sections)
        while waiting:
            for relocation in waiting.pop().relocations:
                target = relocation.symbol.section
                if target and target not in kept and not self.is_kept_elsewhere(relocation.symbol):
                    kept.add(target)
                    waiting.append(target)
        return [section for section in self.compiled.sections
                if section in kept and section.name not in self.plan["startup_sections"]]

    def place_data(self, sections: list[Section], kind: str) -> dict[Section, Place]:
        """Work out where the linker will put one kind of data. It fills this file's ranges in the order the compiler
        wrote the data, each piece right after the one before it. That finds a string's address without a name for it,
        and the address then gives it the name it has in the config."""
        areas = [area for area in self.ranges if area.kind == kind] or [self.room_for_new(kind)]
        places, current, address = {}, 0, areas[0].start
        for section in sections:
            start = align(address, section.alignment)
            while start + section.size > areas[current].end and current + 1 < len(areas):
                current += 1
                start = align(areas[current].start, section.alignment)
            places[section] = Place(areas[current], start)
            address = start + section.size
        return places

    def room_for_new(self, kind: str) -> PlannedRange:
        """Where code or data goes when the file had none of its kind. script.py gives every module such sections."""
        home = self.plan["objects"][0]
        module, linked_as = home["module"], kind
        if kind.startswith(".dtcm"):
            module, linked_as = "dtcm", kind.removeprefix(".dtcm") or ".data"
        return PlannedRange(home["object"], module, kind, f"{linked_as}.new.{module}")

    # --------------------------------------------------------------------------------------- what things are called

    def is_kept_elsewhere(self, symbol: Symbol) -> bool:
        """Whether the game uses another copy of this function or variable: another file's, or the one in the part
        cut from the ROM. Then the config has no name for ours, or only a `local` one: a copy that nobody uses can take
        up space in the game, when it came with something else in its section."""
        if symbol.binding == Binding.LOCAL or symbol.name not in self.names_elsewhere:
            return False
        plain, copy, _ = self.spellings(symbol)
        is_ours = any(copy in area.names or plain in area.names and area.names[plain][1] != "local"
                      for area in self.ranges)
        return not is_ours

    def final_name(self, symbol: Symbol) -> tuple[str, Binding]:
        """What a symbol of this file is called in the linked game."""
        place = self.places.get(symbol.section)
        if place and place.address is not None and symbol.is_named:
            address = place.address + symbol.offset
            for name in self.spellings(symbol):
                if name in place.range.names and place.range.names[name][0] == address:
                    return name, BINDINGS[place.range.names[name][1]]
            if symbol.binding != Binding.GLOBAL:        # no other file relies on its name, so the config's is as good
                for name, (named_address, scope) in place.range.names.items():
                    if named_address == address:
                        return name, BINDINGS[scope]
        if self.is_kept_elsewhere(symbol):
            return symbol.name, Binding.LOCAL           # its name belongs to the copy that was kept
        return symbol.name, symbol.binding

    def name_from_outside(self, symbol: Symbol) -> str:
        """The name another object reaches a symbol by. What is private to this file needs a name no other file has."""
        if symbol.section not in self.places or self.is_kept_elsewhere(symbol):
            return symbol.name
        name, binding = self.final_name(symbol)
        if binding != Binding.LOCAL:
            return name
        if symbol.kind == SymbolKind.SECTION:
            name = f"section{self.compiled.sections.index(symbol.section)}"
        return f"{self.file_name}${name}"

    # ------------------------------------------------------------------------------------------- writing the objects

    def write(self, folder: Path) -> None:
        startup = [section for section in self.compiled.sections if section.name in self.plan["startup_sections"]]
        for part in self.plan["objects"]:
            sections = [section for section, place in self.places.items() if place.range.object_path == part["object"]]
            sections.sort(key=self.compiled.sections.index)
            self.write_part(folder / part["object"], sections + startup)
            startup = []                                # script.py looks for them in the first object

    def write_part(self, path: Path, sections: list[Section]) -> None:
        """Write some sections as an object. A reference to anything outside them becomes one by name."""
        new_sections = {section: self.new_section(section) for section in sections}
        used_by_others = {relocation.symbol for section in self.places if section not in new_sections
                          for relocation in section.relocations}
        definitions = {}
        for section in sections:
            for symbol in self.symbols_in[section]:
                name, binding = self.final_name(symbol)
                if binding == Binding.LOCAL and symbol in used_by_others and not self.is_kept_elsewhere(symbol):
                    name, binding = self.name_from_outside(symbol), Binding.GLOBAL
                definitions[symbol] = Symbol(name, new_sections[section], symbol.offset, symbol.size, symbol.kind,
                                             binding)
        symbols = [*definitions.values(), *self.labels(new_sections)]
        symbols += [mark for section in new_sections.values() for mark in switch_table_marks(section)]

        by_name = {symbol.name: symbol for symbol in symbols if symbol.binding != Binding.LOCAL}
        for section, new_section in new_sections.items():
            for relocation in section.relocations:
                target = definitions.get(relocation.symbol)
                if target is None or self.is_kept_elsewhere(relocation.symbol):
                    name = self.name_from_outside(relocation.symbol)
                    if name not in by_name:
                        by_name[name] = Symbol(name)
                        symbols.append(by_name[name])
                    target = by_name[name]
                new_section.relocations.append(Relocation(relocation.offset, relocation.type, target,
                                                          relocation.addend))
        write_object(path, list(new_sections.values()), symbols, self.compiled.machine_flags)

    def new_section(self, section: Section) -> Section:
        place = self.places.get(section)
        # The compiler marks data for the DTCM as code, and objdiff would show it as instructions.
        flags = section.flags & ~SHF_EXECUTE if section.name.startswith(".dtcm") else section.flags
        return Section(place.range.linked_as if place else section.name, section.type, flags, section.size,
                       section.alignment, section.data)

    def labels(self, new_sections: dict[Section, Section]) -> list[Symbol]:
        """The config's names for places inside these sections."""
        return [Symbol(name, new_section, address - place.address)
                for section, new_section in new_sections.items()
                if (place := self.places.get(section)) and place.address is not None
                for name, address in place.range.labels.items()
                if place.address <= address < place.address + section.size]


def read_range(part: dict, area: dict) -> PlannedRange:
    here = [row for row in part["symbols"] if area["start"] <= row[0] < area["end"]]
    return PlannedRange(part["object"], part["module"], area["kind"], area["linked_as"], area["start"], area["end"],
                        names={name: (address, scope) for address, name, scope in here if scope != "label"},
                        labels={name: address for address, name, scope in here if scope == "label"})


def thumb_switch(register: int) -> bytes:
    """A pattern for how a `switch` in Thumb code starts: compare the register with the last case, branch to the
    default if it is higher, then use it to look up how far to jump. The table comes right after."""
    twice = register << 3 | register
    look_up = struct.pack("<6H", 0x1800 | register << 6 | twice,    # add  r0, r0, r0
                          0x4478 | register,                        # add  r0, pc
                          0x88C0 | twice,                           # ldrh r0, [r0, #6]
                          0x0400 | twice,                           # lsl  r0, r0, #16
                          0x1400 | twice,                           # asr  r0, r0, #16
                          0x4487 | register << 3)                   # add  pc, r0
    compare = re.escape(bytes([0x28 | register]))
    to_default = rb"(?:.\xd8|.\xd9.[\xe0-\xe7])"      # bhi default, or bls over a longer branch to it: b default
    return rb"(.)" + compare + to_default + re.escape(look_up)


THUMB_SWITCH = re.compile(b"|".join(thumb_switch(register) for register in range(8)), re.S)


def switch_table_marks(section: Section) -> list[Symbol]:
    """The marks that say where data starts and code goes on, around each table of a `switch` in Thumb code. The
    compiler leaves them out, and objdiff would show the tables as instructions."""
    marks = []
    for switch in THUMB_SWITCH.finditer(section.data if section.flags & SHF_EXECUTE else b""):
        last_case = switch[switch.lastindex][0]
        end = switch.end() + 2 * (last_case + 1)
        marks += [Symbol("$d", section, switch.end(), binding=Binding.LOCAL),
                  Symbol("$t", section, end, binding=Binding.LOCAL)]
    return marks


def kind_of(section: Section) -> str:
    """`.text` for any code that is called, else the section's own name."""
    is_code = section.flags & SHF_EXECUTE and section.name not in RUN_AT_START
    return CODE if is_code and not section.name.startswith(".dtcm") else section.name


def align(address: int, alignment: int) -> int:
    """The linker starts every section at a multiple of 4 at least."""
    alignment = max(alignment, 4)
    return (address + alignment - 1) // alignment * alignment


def main() -> None:
    arguments = argparse.ArgumentParser(description="Fit a compiled object to the game's layout.")
    arguments.add_argument("source")
    arguments.add_argument("compiled", type=Path)
    arguments.add_argument("plan", type=Path)
    arguments.add_argument("names_elsewhere", type=Path)
    arguments.add_argument("folder", type=Path, help="where the fitted objects go")
    options = arguments.parse_args()
    fitter = Fitter(options.source, ObjectFile.read(options.compiled), json.loads(options.plan.read_text("utf-8")),
                    set(json.loads(options.names_elsewhere.read_text("utf-8"))))
    fitter.write(options.folder)


if __name__ == "__main__":
    run(main)
