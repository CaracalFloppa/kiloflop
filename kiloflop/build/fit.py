"""Step 3 of the build: make the objects the linker takes from the one the compiler wrote.

The rule: each part of a compiled object goes to the address the game's config gives it, takes the name it has there,
and is left out if the config gives it none and nothing that is kept uses it.

The object that comes out holds no addresses, only its parts in the right order. The linker puts all objects one after
the other, in the order of their addresses. So a part is where it belongs when all that is before it has the right size.

A function or variable you add to the game's code has no address in the config yet. It is kept, right after what comes
before it in the source, and all that follows it moves. One that is `static` is kept if something uses it. Library files
leave out everything new that nothing uses, because libraries hold much that the game never used. A source with an entry
that isn't `complete` leaves out everything new, because what is cut from the ROM can't use it.

Three things make this step necessary:
- The original linker dropped code and data the game never uses.
- Several files can hold a copy of the same inline function or vtable, and the linker kept one.
- One source file can end up in several places, such as main memory and the fast ITCM. It then becomes several
  objects.

An object is one file for the linker, and a module is a part of the game that is loaded as a whole: the main program, an
overlay, or what is copied to the CPU's own fast memory (the ITCM for code, the DTCM for data).

The compiler puts each function and each variable in a section of its own, so a section is what gets placed, named or
left out here. What the config says about a source comes as its plan: place.py shows one.

What things are called afterwards, for a source `coop.cpp`:

    what it is                                      compiler's name      name in the game
    something the config names                      _ZN7Chicken3layEv    _ZN7Chicken3layEv
      a copy that other files share, if its         _ZTV7Chicken         _ZTV7Chicken@coop
        module has two under this name
      something `static`, if its module has two     update               coop$update
    a string, or anything else that only this       @1234                data_02101a40: what the config has at its
      file uses                                                            address, if it has a name there
    a copy that isn't the one the game uses         _ZTV7Chicken         _ZTV7Chicken, but hidden from other objects.
                                                                           All references go to the other copy
    something `static` that a second object of      eggs                 coop$eggs
      this source uses
    anything new                                    _ZN7Chicken4hopEv    _ZN7Chicken4hopEv

An example, the string in `show("Cluck!")`. The compiler calls it `@1234`, and tomorrow, with one more string before it,
`@1235`. `place_data` finds where it goes: the plan says that this source has 0x02101a40 to 0x02101a60 in .data, and the
strings go there in their order, so the first one is at 0x02101a40. `final_name` then looks that address up in the
plan. symbols.txt calls it `text_cluck`, and nobody else can know the name `@1234`, so the string becomes `text_cluck`.
A variable that other files may use would keep its own name, or they wouldn't find it.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from kiloflop.build.switch_tables import switch_table_marks
from kiloflop.errors import run
from kiloflop.formats.dsd import AUTOMATIC_NAME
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


@dataclass(frozen=True)
class ConfigName:
    """What symbols.txt calls something."""
    full_name: str                      # as it is there: `_ZTV7Chicken@coop`, `coop$update`
    source_name: str                    # as the compiler knows it: `_ZTV7Chicken`, `update`
    address: int
    binding: Binding


@dataclass(eq=False)
class PlannedRange:
    """Addresses the config gives this source in one of its objects."""
    object_path: str
    module: str
    kind: str                           # the section name the compiler uses: .text, .rodata, .dtcm, ...
    linked_as: str                      # the section name the linker script uses: .text, .rodata.first, ...
    start: int = 0
    end: int = 0
    names: list[ConfigName] = field(default_factory=list)       # of the functions and variables here
    labels: dict[str, int] = field(default_factory=dict)        # of places inside them, with the address of each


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
        self.ranges = [read_range(part, area, self.file_name) for part in plan["objects"] for area in part["ranges"]]
        names = [name for area in self.ranges for name in area.names]
        self.known_names = {name.source_name for name in names}
        # If the config names our copy, that is the one the game uses. But a `local` name marks a copy that nobody uses:
        # it is only in the game because it came with something else in its section.
        self.names_elsewhere = names_elsewhere - {name.source_name for name in names if name.binding != Binding.LOCAL}
        # Where C1 and C2 are the same code, the config can have one of them as a label of the other. The compiler still
        # writes both, and the game has only one.
        addresses = {(name.source_name, name.address) for name in names}
        self.names_elsewhere |= {
            label for area in self.ranges for label, address in area.labels.items()
            if other_constructor(label) != label and (other_constructor(label), address) in addresses}
        self.symbols_in: dict[Section, list[Symbol]] = {section: [] for section in compiled.sections}
        for symbol in compiled.symbols:
            if symbol.section:
                self.symbols_in[symbol.section].append(symbol)
        self.places = self.place_everything()
        self.used_by_two_objects = {
            relocation.symbol for section, place in self.places.items() for relocation in section.relocations
            if (target := self.places.get(relocation.symbol.section))
            and target.range.object_path != place.range.object_path}

    # ------------------------------------------------------------------------------------------- where things go

    def place_everything(self) -> dict[Section, Place]:
        """Say where each section goes. One that is missing from the result is left out of the game."""
        named = {section: place for section in self.compiled.sections if (place := self.named_place(section))}
        kept = self.with_everything_used([section for section in self.compiled.sections
                                          if section in named or (self.plan["keep_new"] and self.is_new(section))])
        # Something that isn't code can be among the code, by name: the SDK puts the version text of a library there.
        places = {section: named[section] for section in kept
                  if section in named and named[section].range.kind == CODE != kind_of(section)}
        # A new function goes in the range of the function before it. The first one starts in the source's first range.
        code_range = next((area for area in self.ranges if area.kind == CODE), None) or self.room_for_new(CODE)
        for section in kept:
            if kind_of(section) == CODE:
                places[section] = named.get(section) or Place(code_range, None)
                code_range = places[section].range
        for kind in dict.fromkeys(kind_of(section) for section in kept):
            if kind != CODE:
                places.update(self.place_data([section for section in kept
                                               if kind_of(section) == kind and section not in places], kind))
        return places

    def named_place(self, section: Section) -> Place | None:
        """The place of a section that holds something the config names."""
        # The compiler's kind of section comes first: a function and a variable can have the same name.
        areas = sorted((area for area in self.ranges if area.kind in (kind_of(section), CODE)),
                       key=lambda area: area.kind != kind_of(section))
        for symbol in self.symbols_in[section]:
            if symbol.is_named and not is_numbered(symbol.name):
                for area in areas:
                    for name in area.names:
                        if name.source_name == symbol.name:
                            return Place(area, name.address - symbol.offset)
        return None

    def is_new(self, section: Section) -> bool:
        """Whether the section holds something that another file could use and the config doesn't know. The compiler
        writes each constructor and destructor twice, for a whole object (C1, D1) and for the base part of a larger one
        (C2, D2). The game mostly uses one of them, so neither is new if the config has the other."""
        usable = [symbol.name for symbol in self.symbols_in[section]
                  if symbol.is_named and symbol.binding == Binding.GLOBAL and not self.is_kept_elsewhere(symbol)]
        return section.is_loaded and any(other_constructor(name) not in self.known_names for name in usable)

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
        and the address then gives it the name it has in the config. The addresses that the config has for named data
        only say what is kept: if the order is wrong, the comparison with the ROM says so."""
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
        module, section = home["module"], kind
        if kind.startswith(".dtcm"):                    # the compiler's names for data there: .dtcm and .dtcm.bss
            module, section = "dtcm", ".bss" if kind.endswith(".bss") else ".data"
        return PlannedRange(home["object"], module, kind, f"{section}.new.{module}")

    # --------------------------------------------------------------------------------------- what things are called

    def is_kept_elsewhere(self, symbol: Symbol) -> bool:
        """Whether the game uses another copy of this function or variable: another file's, or the one in the part
        cut from the ROM. Something called by its address, `func_02001234`, is there too as long as the config doesn't
        give this source that address: place.py leaves such names out of names_elsewhere."""
        if symbol.binding == Binding.LOCAL:
            return False
        return symbol.name in self.names_elsewhere or (
            symbol.name not in self.known_names and AUTOMATIC_NAME.fullmatch(symbol.name) is not None)

    def final_name(self, symbol: Symbol) -> tuple[str, Binding]:
        """What a symbol of this file is called in the linked game. This file's docstring has a table of the cases."""
        name, binding = symbol.name, Binding.LOCAL if self.is_kept_elsewhere(symbol) else symbol.binding
        place = self.places.get(symbol.section)
        if place and place.address is not None and symbol.is_named:
            here = [name for name in place.range.names if name.address == place.address + symbol.offset]
            by_name = [name for name in here if name.source_name == symbol.name]
            # A name that other files may use has to stay. Without one, whatever the config has here is as good.
            known = by_name or (here if symbol.binding != Binding.GLOBAL else [])
            if known:
                name, binding = known[0].full_name, known[0].binding
        if binding == Binding.LOCAL and symbol in self.used_by_two_objects and not self.is_kept_elsewhere(symbol):
            if symbol.kind == SymbolKind.SECTION:
                name = f"section{self.compiled.sections.index(symbol.section)}"
            return f"{self.file_name}${name}", Binding.GLOBAL
        return name, binding

    # ------------------------------------------------------------------------------------------- writing the objects

    def write(self, folder: Path) -> dict[str, list[Place | None]]:
        """Write the source's objects. For each, by its path in `folder`: where its sections go, in their order."""
        startup = [section for section in self.compiled.sections if section.name in self.plan["startup_sections"]]
        written = {}
        for part in self.plan["objects"]:
            sections = [section for section, place in self.places.items() if place.range.object_path == part["object"]]
            sections.sort(key=self.compiled.sections.index)
            self.write_part(folder / part["object"], sections + startup)
            written[part["object"]] = [self.places.get(section) for section in sections + startup]
            startup = []                                # script.py looks for them in the first object
        return written

    def write_part(self, path: Path, sections: list[Section]) -> None:
        """Write some sections as an object. A reference to anything outside them becomes one by name."""
        new_sections = {section: self.new_section(section) for section in sections}
        definitions = {}
        for section in sections:
            for symbol in self.symbols_in[section]:
                name, binding = self.final_name(symbol)
                definitions[symbol] = Symbol(name, new_sections[section], symbol.offset, symbol.size, symbol.kind,
                                             binding)
        symbols = [*definitions.values(), *self.labels(new_sections)]
        symbols += [mark for section in new_sections.values() for mark in switch_table_marks(section)]

        by_name = {symbol.name: symbol for symbol in symbols if symbol.binding != Binding.LOCAL}
        for section, new_section in new_sections.items():
            for relocation in section.relocations:
                target = definitions.get(relocation.symbol)
                is_elsewhere = self.is_kept_elsewhere(relocation.symbol)
                if target is None or is_elsewhere:
                    name = relocation.symbol.name if is_elsewhere else self.final_name(relocation.symbol)[0]
                    if name not in by_name:
                        by_name[name] = Symbol(name)
                        symbols.append(by_name[name])
                    target = by_name[name]
                new_section.relocations.append(Relocation(relocation.offset, relocation.type, target,
                                                          relocation.addend))
        write_object(path, list(new_sections.values()), symbols, self.compiled.machine_flags)

    def new_section(self, section: Section) -> Section:
        place = self.places.get(section)
        # The compiler marks data for the DTCM and the SDK's version texts as code, and objdiff would show instructions.
        flags = section.flags & ~SHF_EXECUTE if section.name.startswith((".dtcm", ".version")) else section.flags
        return Section(place.range.linked_as if place else section.name, section.type, flags, section.size,
                       section.alignment, section.data)

    def labels(self, new_sections: dict[Section, Section]) -> list[Symbol]:
        """The config's names for places inside these sections."""
        return [Symbol(name, new_section, address - place.address)
                for section, new_section in new_sections.items()
                if (place := self.places.get(section)) and place.address is not None
                for name, address in place.range.labels.items()
                if place.address <= address < place.address + section.size]


def read_range(part: dict, area: dict, file_name: str) -> PlannedRange:
    names, labels = [], {}
    for address, name, scope in part["symbols"]:
        if area["start"] <= address < area["end"]:
            if scope == "label":
                labels[name] = address
            else:
                source_name = name.removeprefix(f"{file_name}$").removesuffix(f"@{file_name}")
                names.append(ConfigName(name, source_name, address, BINDINGS[scope]))
    return PlannedRange(part["object"], part["module"], area["kind"], area["linked_as"], area["start"], area["end"],
                        names, labels)


def other_constructor(name: str) -> str:
    """The name of a constructor's or destructor's other version: C2 for C1, D1 for D2. Any other name stays."""
    return re.sub(r"([CD])([12])E", lambda kind: f"{kind[1]}{3 - int(kind[2])}E", name)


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
