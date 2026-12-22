"""Step 3 of the build: make the objects the linker takes from the one the compiler wrote.

The rule: each part of a compiled object goes to the address the game's config gives it, takes the name it has there,
and is left out if the config gives it none and nothing that is kept uses it.

A function or variable you add to the game's code has no address in the config yet. It is kept, right after what comes
before it in the source. Only library files leave such things out, because libraries hold much that the game never used.

Three things make this step necessary:
- The original linker dropped code and data the game never uses.
- Several files can hold a copy of the same inline function or vtable, and the linker kept one.
- One source file can end up in several places, such as main memory and the fast ITCM. It then becomes several
  objects.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from kiloflop.formats.elf import (
    SHF_EXECUTE,
    Binding,
    ObjectFile,
    Relocation,
    Section,
    Symbol,
    SymbolKind,
    write_object,
)

BINDINGS = {"local": Binding.LOCAL, "global": Binding.GLOBAL, "weak": Binding.ANY}
CODE = ".text"
RUN_AT_START = (".init", ".ctor")       # static constructors and the table that lists them: nothing refers to them


@dataclass(eq=False)
class Range:
    """Addresses the config gives this source in one of its objects."""
    object_path: str
    module: str
    compiled: str                       # the section name the compiler uses
    linked: str                         # the section name the linker script uses
    start: int = 0
    end: int = 0
    # What symbols.txt calls the things here, name -> (address, scope), and its names for places inside them.
    names: dict[str, tuple[int, str]] = field(default_factory=dict)
    labels: dict[str, int] = field(default_factory=dict)


@dataclass(eq=False)
class Place:
    range: Range
    address: int | None                 # None when the config names nothing in the section


class Fitter:
    def __init__(self, source: str, compiled: ObjectFile, plan: dict, names_elsewhere: set[str]):
        self.file_name = PurePosixPath(source).stem
        self.compiled = compiled
        self.plan = plan
        self.names_elsewhere = names_elsewhere
        self.ranges = [
            Range(part["object"], part["module"], area["compiled"], area["linked"], area["start"], area["end"],
                  {name: (address, scope) for address, name, scope in part["symbols"]
                   if area["start"] <= address < area["end"] and scope != "label"},
                  {name: address for address, name, scope in part["symbols"]
                   if area["start"] <= address < area["end"] and scope == "label"})
            for part in plan["objects"] for area in part["ranges"]]
        self.symbols_of: dict[int, list[Symbol]] = {id(section): [] for section in compiled.sections}
        for symbol in compiled.symbols:
            if symbol.section:
                self.symbols_of[id(symbol.section)].append(symbol)
        self.places: dict[int, Place] = {}
        self.place_everything()

    # ------------------------------------------------------------------------------------------- where things go

    def spellings(self, symbol: Symbol) -> tuple[str, str, str]:
        """The names symbols.txt may use. A module can hold two things of one name, so a copy of a shared function
        may be written `name@file`, and a static one `file$name`."""
        return symbol.name, f"{symbol.name}@{self.file_name}", f"{self.file_name}${symbol.name}"

    def find(self, symbol: Symbol, kind: str) -> tuple[Range, str] | None:
        """The range that names this symbol, and the name it uses."""
        for name in self.spellings(symbol):
            for area in self.ranges:
                if area.compiled == kind and name in area.names:
                    return area, name
        return None

    def named_place(self, section: Section) -> Place | None:
        for symbol in self.symbols_of[id(section)]:
            if symbol.is_named and not is_numbered(symbol.name) and (found := self.find(symbol, section_kind(section))):
                area, name = found
                return Place(area, area.names[name][0] - symbol.offset)
        return None

    def place_everything(self) -> None:
        named = {id(section): place for section in self.compiled.sections
                 if section.is_loaded and (place := self.named_place(section))}
        kept = self.with_everything_used([section for section in self.compiled.sections
                                          if id(section) in named or self.plan["keep_new"] and self.is_new(section)])

        code_range = next((area for area in self.ranges if area.compiled == CODE), None)
        for section in kept:
            if section_kind(section) == CODE:
                place = named.get(id(section)) or Place(code_range, None)
                self.places[id(section)] = place
                code_range = place.range        # a new function goes after the one before it
        for kind in dict.fromkeys(section_kind(section) for section in kept):
            if kind != CODE:
                self.place_data([section for section in kept if section_kind(section) == kind], kind)

    def is_new(self, section: Section) -> bool:
        """Whether the section holds something another file could use and the config does not know."""
        return section.is_loaded and any(
            symbol.is_named and symbol.binding == Binding.GLOBAL and not self.is_spare_constructor(symbol.name)
            for symbol in self.symbols_of[id(section)])

    def is_spare_constructor(self, name: str) -> bool:
        """The compiler writes each constructor and destructor twice: for a whole object (C1, D1) and for the base
        part of a larger one (C2, D2). Mostly the game uses one of the two."""
        twin = re.sub(r"([CD])([12])E", lambda kind: f"{kind[1]}{3 - int(kind[2])}E", name)
        twin_is_used = any(twin in area.names for area in self.ranges)
        return twin != name and (twin_is_used or re.search("[CD]2E", name) is not None)

    def with_everything_used(self, sections: list[Section]) -> list[Section]:
        """These sections and all they refer to, directly or not, in the order the compiler wrote them."""
        kept, waiting = {id(section) for section in sections}, list(sections)
        while waiting:
            for relocation in waiting.pop().relocations:
                target = relocation.symbol.section
                if target and id(target) not in kept and not self.is_kept_elsewhere(relocation.symbol):
                    kept.add(id(target))
                    waiting.append(target)
        return [section for section in self.compiled.sections
                if id(section) in kept and section.name not in self.plan["startup_sections"]]

    def place_data(self, sections: list[Section], kind: str) -> None:
        """Lay out one kind of data in this file's ranges, in the order the compiler wrote it. Most data has no name
        in the config: a string is found by its place between its neighbours."""
        areas = [area for area in self.ranges if area.compiled == kind]
        if not areas:                           # the file had none of this kind: link.py makes room for it
            home, linked = self.ranges[0], kind
            module = home.module
            if kind.startswith(".dtcm"):
                module, linked = "dtcm", kind.removeprefix(".dtcm") or ".data"
            areas = [Range(home.object_path, module, kind, f"{linked}.new.{module}")]
        current, address = 0, areas[0].start
        for section in sections:
            start = align(address, section.alignment)
            while start + section.size > areas[current].end and current + 1 < len(areas):
                current += 1
                start = align(areas[current].start, section.alignment)
            self.places[id(section)] = Place(areas[current], start)
            address = start + section.size

    # --------------------------------------------------------------------------------------- what things are called

    def is_kept_elsewhere(self, symbol: Symbol) -> bool:
        """Whether the game uses another copy of this function or variable: another file's, or the one in the part
        cut from the ROM. A copy of ours that the config marks `local` can still take up space in the game: it came
        with something else in its section."""
        if symbol.binding == Binding.LOCAL or symbol.name not in self.names_elsewhere:
            return False
        plain, copy, _ = self.spellings(symbol)
        return not any(area.names.get(plain, (0, "local"))[1] != "local" or copy in area.names for area in self.ranges)

    def final_name(self, symbol: Symbol, place: Place) -> tuple[str, Binding]:
        """What a symbol defined in this file is called in the linked game."""
        if symbol.is_named and place.address is not None:
            for name in self.spellings(symbol):
                address, scope = place.range.names.get(name, (None, ""))
                if address == place.address + symbol.offset:
                    return name, BINDINGS[scope]
            if symbol.binding != Binding.GLOBAL:        # no other file relies on its name, so the config's is as good
                for name, (address, scope) in place.range.names.items():
                    if address == place.address + symbol.offset:
                        return name, BINDINGS[scope]
        if self.is_kept_elsewhere(symbol):
            return symbol.name, Binding.LOCAL   # its name belongs to the copy that was kept
        return symbol.name, symbol.binding

    # ------------------------------------------------------------------------------------------- writing the objects

    def write(self, folder: Path) -> None:
        for part in self.plan["objects"]:
            path = part["object"]
            sections = [section for section in self.compiled.sections
                        if (place := self.places.get(id(section))) and place.range.object_path == path]
            if part is self.plan["objects"][0]:
                sections += [section for section in self.compiled.sections
                             if section.name in self.plan["startup_sections"] and section not in sections]
            self.write_one(folder / path, sections)

    def write_one(self, path: Path, sections: list[Section]) -> None:
        """Write some sections as an object. A reference to anything outside them becomes one by name."""
        definitions: dict[int, Symbol] = {}
        labels = []
        new_sections = []
        for section in sections:
            new_section = self.new_section(section)
            new_sections.append(new_section)
            for symbol in self.symbols_of[id(section)]:
                definitions[id(symbol)] = self.new_definition(symbol, new_section)
            labels += self.labels_in(section, new_section)

        by_name = {symbol.name: symbol for symbol in (*labels, *definitions.values()) if symbol.binding != Binding.LOCAL}
        outside: dict[str, Symbol] = {}

        def target_of(symbol: Symbol) -> Symbol:
            if id(symbol) in definitions and not self.is_kept_elsewhere(symbol):
                return definitions[id(symbol)]
            name = self.name_from_outside(symbol)
            return by_name.get(name) or outside.setdefault(name, Symbol(name))

        for section, new_section in zip(sections, new_sections, strict=True):
            new_section.relocations = [Relocation(old.offset, old.type, target_of(old.symbol), old.addend)
                                       for old in section.relocations]
        write_object(path, new_sections, [*definitions.values(), *labels, *outside.values()], self.compiled.machine_flags)

    def new_section(self, section: Section) -> Section:
        place = self.places.get(id(section))
        name = place.range.linked if place else section.name
        flags = section.flags
        if section_kind(section) != CODE and section.name.startswith(".dtcm"):
            flags &= ~SHF_EXECUTE               # the compiler marks DTCM data as code
        return Section(name, section.type, flags, section.size, section.alignment, section.data)

    def labels_in(self, section: Section, new_section: Section) -> list[Symbol]:
        place = self.places.get(id(section))
        if place is None or place.address is None:
            return []
        return [Symbol(name, new_section, address - place.address) for name, address in place.range.labels.items()
                if place.address <= address < place.address + section.size]

    def new_definition(self, symbol: Symbol, new_section: Section) -> Symbol:
        place = self.places.get(id(symbol.section))
        name, binding = self.final_name(symbol, place) if place else (symbol.name, symbol.binding)
        if binding == Binding.LOCAL and self.is_used_by_another_object(symbol):
            name, binding = self.name_from_outside(symbol), Binding.GLOBAL
        return Symbol(name, new_section, symbol.offset, symbol.size, symbol.kind, binding)

    def is_used_by_another_object(self, symbol: Symbol) -> bool:
        if len(self.plan["objects"]) == 1 or self.is_kept_elsewhere(symbol):
            return False
        home = self.places[id(symbol.section)].range.object_path
        return any(relocation.symbol is symbol for section in self.compiled.sections
                   if (place := self.places.get(id(section))) and place.range.object_path != home
                   for relocation in section.relocations)

    def name_from_outside(self, symbol: Symbol) -> str:
        """The name another object reaches a symbol by. One that is private to this file needs a name that is not
        used in any other."""
        place = self.places.get(id(symbol.section)) if symbol.section else None
        if place is None or self.is_kept_elsewhere(symbol):
            return symbol.name
        name, binding = self.final_name(symbol, place)
        if binding != Binding.LOCAL:
            return name
        if symbol.kind == SymbolKind.SECTION:
            return f"{self.file_name}$section{self.compiled.sections.index(symbol.section)}"
        return f"{self.file_name}${symbol.name}"


def section_kind(section: Section) -> str:
    """`.text` for any code that is called, else the section's own name."""
    is_code = section.flags & SHF_EXECUTE and section.name not in RUN_AT_START
    return CODE if is_code and not section.name.startswith(".dtcm") else section.name


def is_numbered(name: str) -> bool:
    """Whether the compiler made the name up: `@1234` for a string, `count$1234` for a variable that is static inside
    a function. Any change to a header changes the number, so these are known by their place alone."""
    return re.search(r"[@$]\d+$", name) is not None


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
    main()
