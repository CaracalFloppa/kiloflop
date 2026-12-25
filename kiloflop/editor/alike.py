"""Make your object as easy to compare with the original as it can be, for objdiff and `kiloflop diff`.

An object holds more than bytes, so the objects of a source that matches can still differ:

- One place can have two names. Where the source says "the end of this table", dsd may have the name of what comes
  after it. When the original's function refers to the same address as yours, yours gets the name it has there.
- NitroSDK's sources use names that only the linker script defines, such as SDK_IRQ_STACKSIZE. The ROM has a number.
  Yours gets what the ROM has at that place. Only the comparison of the linked game can say whether it is the right one.
- The compiler puts each variable in a section of its own, where the original has one section for all of a kind.
- The linker fills up to the next multiple of 4 with zeros. The original has those in its last piece of data, too.
- The assembler doesn't say which of its names are functions, or how long they are. The original does.

What still differs after this is the code. It is done to a copy that one_source.py makes for the comparison. The objects
that ninja links keep their own names, and it is the comparison with the ROM that says whether those are right.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass

from kiloflop.build.fit import Place, align
from kiloflop.build.split import functions_apart
from kiloflop.formats.elf import SHF_EXECUTE, ObjectFile, Relocation, Section, Symbol, SymbolKind

Address = tuple[str, int]               # a module and an address in it: two overlays can have the same addresses
ABSOLUTE, BRANCH = 2, 1                 # R_ARM_ABS32, a word that holds an address, and R_ARM_PC24, a call or jump


@dataclass(frozen=True)
class Names:
    """What a name in either object stands for."""
    addresses: dict[str, set[Address]]
    linker: frozenset[str]              # defined in the linker script


def make_alike(yours: ObjectFile, places: list[Place | None], original: ObjectFile, part: dict,
               names: Names) -> ObjectFile:
    """Do all of the above to your object. `places` has where fit.py put each of its sections, and `part` is what the
    source's plan says of this object."""
    module = part["module"]
    sections = {section: place.address for section, place in zip(yours.sections, places, strict=True)
                if place and place.address is not None}
    contents = OriginalContents(original, part, names)
    by_name = {symbol.name: symbol for symbol in yours.symbols if symbol.is_named}
    for section, start in sections.items():
        references = []
        for reference in section.relocations:
            place, symbol = start + reference.offset, reference.symbol
            targets = ({(module, sections[symbol.section] + symbol.offset)} if symbol.section in sections
                       else names.addresses.get(symbol.name, set()))
            targets = {(where, address + reference.addend) for where, address in targets}
            if symbol.name in names.linker:
                same = contents.by_place.get(place)
            else:
                same = contents.by_target(start, section.size, reference.type, targets, (symbol.name, reference.addend))
            if same:
                target = by_name.setdefault(same.symbol.name, Symbol(same.symbol.name))
                references.append(Relocation(reference.offset, reference.type, target, same.addend))
            elif (number := contents.number(place, reference.type)) is not None and (
                    symbol.name in names.linker or number in {address for _, address in targets}):
                section.data = b"".join((section.data[:reference.offset], contents.bytes_at(place),
                                         section.data[reference.offset + 4:]))
            else:
                references.append(reference)
        section.relocations = references
    known = set(yours.symbols)
    yours.symbols += [symbol for symbol in by_name.values() if symbol not in known]

    functions = {symbol.name: symbol for symbol in original.symbols if symbol.kind == SymbolKind.FUNCTION}
    assembled = [symbol for symbol in yours.symbols
                 if symbol.kind == SymbolKind.NONE and symbol.section and symbol.name in functions]
    for symbol in assembled:
        symbol.kind, symbol.size = SymbolKind.FUNCTION, functions[symbol.name].size
        copy_marks(functions[symbol.name], original, symbol, yours)
    return functions_apart(filled_up(data_together(yours), original))


def copy_marks(function: Symbol, original: ObjectFile, your_function: Symbol, yours: ObjectFile) -> None:
    """dsd takes a table inside an assembled function for instructions. Show yours in the same way."""
    end = your_function.offset + your_function.size
    yours.symbols = [symbol for symbol in yours.symbols
                     if not (symbol.is_mapping and symbol.section is your_function.section
                             and your_function.offset <= symbol.offset < end)]
    yours.symbols += [Symbol(mark.name, your_function.section, mark.offset - function.offset + your_function.offset, 0,
                             mark.kind, mark.binding)
                      for mark in original.symbols if mark.is_mapping and mark.section is function.section
                      and function.offset <= mark.offset < function.offset + function.size]


class OriginalContents:
    """The words and references of an object that dsd cut from the ROM, by their address."""

    def __init__(self, original: ObjectFile, part: dict, names: Names):
        self.names = names

        def is_here(module: str, address: int) -> bool:         # two files of a module can use the same name
            return module == part["module"] and any(area["start"] <= address < area["end"] for area in part["ranges"])

        self.sections: list[tuple[int, Section]] = []
        self.by_place: dict[int, Relocation] = {}
        for section in original.sections:
            start = next((place[1] - symbol.offset for symbol in original.symbols if symbol.section is section
                          for place in names.addresses.get(symbol.name, ()) if is_here(*place)), None)
            if start is not None:
                self.sections.append((start, section))
                self.by_place |= {start + reference.offset: reference for reference in section.relocations}
        self.places = sorted(self.by_place)

    def by_target(self, start: int, size: int, kind: int, targets: set[Address], yours: tuple[str, int]
                  ) -> Relocation | None:
        """A reference to one of these targets in the `size` bytes from `start`, by the name yours has if possible."""
        found = None
        for place in self.places[bisect_left(self.places, start):bisect_left(self.places, start + size)]:
            reference = self.by_place[place]
            if reference.type == kind:
                if (reference.symbol.name, reference.addend) == yours:
                    return reference
                if any((module, address + reference.addend) in targets
                       for module, address in self.names.addresses.get(reference.symbol.name, ())):
                    found = found or reference
        return found

    def bytes_at(self, address: int) -> bytes | None:
        """Four bytes that dsd found no reference in."""
        return next((section.data[address - start:address - start + 4] for start, section in self.sections
                     if section.data and address not in self.by_place and start <= address <= start + section.size - 4),
                    None)

    def number(self, address: int, kind: int) -> int | None:
        """The address that the four bytes there stand for, as a reference of this kind would add it up."""
        contents = self.bytes_at(address)
        if contents is None or kind not in (ABSOLUTE, BRANCH):
            return None
        number = int.from_bytes(contents, "little")
        if kind == ABSOLUTE:
            return number
        return address + (((number & 0xFFFFFF) ^ 0x800000) - 0x800000) * 4     # 24 bits with a sign: how many words on


def data_together(object_file: ObjectFile) -> ObjectFile:
    """Join the data sections that have the same name, each where the linker would put it."""
    alike = defaultdict(list)
    for section in object_file.sections:
        alike[section.name if not section.flags & SHF_EXECUTE else section].append(section)
    joined, moved = [], {}
    for parts in alike.values():
        whole = parts[0]
        joined.append(whole)
        moved[whole] = (whole, 0)
        for part in parts[1:]:
            offset = align(whole.size, part.alignment)
            moved[part] = (whole, offset)
            if whole.data or part.data:
                whole.data = whole.data.ljust(offset, b"\0") + part.data
            whole.size, whole.alignment = offset + part.size, max(whole.alignment, part.alignment)
            whole.relocations += [Relocation(offset + reference.offset, reference.type, reference.symbol,
                                             reference.addend) for reference in part.relocations]
    for symbol in object_file.symbols:
        if symbol.section:
            symbol.section, offset = moved[symbol.section]
            symbol.offset += offset
    return ObjectFile(object_file.machine_flags, joined, object_file.symbols)


def filled_up(yours: ObjectFile, original: ObjectFile) -> ObjectFile:
    """Give your data the zeros that the original has after it, up to the next multiple of 4. For dsd they are part of
    the last string or variable, unless symbols.txt has its size."""
    originals = {section.name: section for section in original.sections if not section.flags & SHF_EXECUTE}
    sizes = {symbol.name: symbol.size for symbol in original.symbols if symbol.section}
    for section in yours.sections:
        same = originals.get(section.name)
        if section.flags & SHF_EXECUTE or not section.data or not same or not same.data:
            continue
        zeros = same.data[section.size:]
        if zeros and same.size == align(section.size, 4) and not any(zeros):
            for symbol in yours.symbols:
                if symbol.section is section and symbol.offset + symbol.size == section.size:
                    symbol.size = sizes.get(symbol.name, symbol.size)
            section.data, section.size = section.data + zeros, same.size
    return yours
