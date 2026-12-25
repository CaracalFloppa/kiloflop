"""ELF32 object files, as the Metrowerks compiler writes them and its linker reads them.

An `ObjectFile` is a list of sections and a list of symbols. Sections hold their own relocations, and a relocation
points at a `Symbol`, not at a number, so a part of an object can be written as a new object without renumbering:

    compiled = ObjectFile.read(path)
    write_object(new_path, [some of compiled.sections], [some of compiled.symbols])
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path

from kiloflop.files import write_if_changed

FILE_HEADER = struct.Struct("<16sHHIIIIIHHHHHH")
SECTION_HEADER = struct.Struct("<10I")
SYMBOL = struct.Struct("<IIIBBH")
RELOCATION = struct.Struct("<IIi")
SHORT_RELOCATION = struct.Struct("<II")         # without the addend, which is in the place it is for

SHT_PROGBITS, SHT_SYMTAB, SHT_STRTAB, SHT_RELA, SHT_NOBITS, SHT_REL, SHT_GROUP = 1, 2, 3, 4, 8, 9, 17
SHF_WRITE, SHF_ALLOC, SHF_EXECUTE = 1, 2, 4
SHN_UNDEFINED, SHN_FIRST_RESERVED = 0, 0xFF00


class Binding(IntEnum):
    LOCAL = 0
    GLOBAL = 1
    WEAK = 2
    # The Metrowerks tools' two own kinds. Several objects may define such a symbol, and the linker keeps one.
    MULTIPLE = 13
    ANY = 14


class SymbolKind(IntEnum):
    NONE = 0
    OBJECT = 1
    FUNCTION = 2
    SECTION = 3
    FILE = 4


@dataclass(eq=False)
class Symbol:
    name: str
    section: Section | None = None      # None: defined in another object
    offset: int = 0                     # from the start of its section
    size: int = 0
    kind: SymbolKind = SymbolKind.NONE
    binding: Binding = Binding.GLOBAL
    reserved_index: int = 0             # a section number with a special meaning (absolute, common), else 0

    @property
    def is_mapping(self) -> bool:
        """`$a`, `$t` and `$d` mark where ARM code, Thumb code and data start inside a section."""
        return self.name[:2] in ("$a", "$t", "$d") and self.name[2:3] in ("", ".")

    @property
    def is_named(self) -> bool:
        """Whether the symbol stands for something in the source, and not for a section or a mapping mark."""
        return bool(self.name) and self.kind != SymbolKind.SECTION and not self.is_mapping


@dataclass(eq=False)
class Relocation:
    offset: int
    type: int
    symbol: Symbol
    addend: int


@dataclass(eq=False)
class Section:
    name: str
    type: int
    flags: int
    size: int
    alignment: int
    data: bytes = b""                   # empty for .bss, which only has a size
    relocations: list[Relocation] = field(default_factory=list)

    @property
    def is_loaded(self) -> bool:
        """Whether the section takes up memory in the game, unlike debug information."""
        return bool(self.flags & SHF_ALLOC)


@dataclass(eq=False)
class ObjectFile:
    machine_flags: int
    sections: list[Section]             # only those with contents of their own, not the symbol and string tables
    symbols: list[Symbol]

    @classmethod
    def read(cls, path: Path) -> ObjectFile:
        """Read a relocatable object or a linked program."""
        contents = path.read_bytes()
        if contents[:4] != b"\x7fELF":
            raise ValueError(f"{path} is not an ELF file")
        file_header = FILE_HEADER.unpack_from(contents)
        table_offset, machine_flags = file_header[6], file_header[7]
        section_count, names_index = file_header[12], file_header[13]
        headers = [SECTION_HEADER.unpack_from(contents, table_offset + index * SECTION_HEADER.size)
                   for index in range(section_count)]

        def text_at(string_table: int, offset: int) -> str:
            start = headers[string_table][4] + offset
            return contents[start:contents.index(b"\0", start)].decode("latin-1")

        sections: dict[int, Section] = {}
        for index, (name, kind, flags, _address, offset, size, _link, _info, alignment, _entry) in enumerate(headers):
            if index and kind not in (SHT_SYMTAB, SHT_STRTAB, SHT_RELA, SHT_REL, SHT_GROUP):
                body = b"" if kind == SHT_NOBITS else contents[offset:offset + size]
                sections[index] = Section(text_at(names_index, name), kind, flags, size, alignment, body)

        symbols: list[Symbol] = []
        for kind, offset, size, strings in ((h[1], h[4], h[5], h[6]) for h in headers):
            if kind != SHT_SYMTAB:
                continue
            for name, value, length, info, _other, index in SYMBOL.iter_unpack(contents[offset:offset + size]):
                symbols.append(Symbol(text_at(strings, name), sections.get(index), value, length,
                                      SymbolKind(info & 0xF), Binding(info >> 4),
                                      index if index >= SHN_FIRST_RESERVED else 0))

        for kind, offset, size, target in ((h[1], h[4], h[5], h[7]) for h in headers):
            if kind == SHT_RELA and target in sections:
                sections[target].relocations = [
                    Relocation(place, info & 0xFF, symbols[info >> 8], addend)
                    for place, info, addend in RELOCATION.iter_unpack(contents[offset:offset + size])]
            if kind == SHT_REL and target in sections:
                sections[target].relocations = [            # what each adds is in its place: see gcc/original.py
                    Relocation(place, info & 0xFF, symbols[info >> 8], 0)
                    for place, info in SHORT_RELOCATION.iter_unpack(contents[offset:offset + size])]
        return cls(machine_flags, list(sections.values()), symbols[1:])


def is_numbered(name: str) -> bool:
    """Whether the compiler made the name up: `@1234` for a string, `count$1234` for a variable that is static inside
    a function. Any change to a header changes the number, so these are known by their place alone."""
    return re.search(r"[@$]\d+$", name) is not None


def write_object(path: Path, sections: list[Section], symbols: list[Symbol], machine_flags: int,
                 addends_in_place: bool = False) -> None:
    """Write a relocatable object. Every symbol a relocation uses must be in `symbols`. With `addends_in_place`, the
    sections' contents have the relocations' addends already, and the relocations go without."""
    ordered = sorted(symbols, key=lambda symbol: symbol.binding != Binding.LOCAL)   # ELF wants the local ones first
    first_global = 1 + sum(symbol.binding == Binding.LOCAL for symbol in ordered)
    symbol_numbers = {symbol: number for number, symbol in enumerate(ordered, 1)}
    section_numbers = {section: number for number, section in enumerate(sections, 1)}
    symbol_table_number = len(sections) + 1

    names, name_offsets = bytearray(b"\0"), {"": 0}

    def name_offset(name: str) -> int:
        if name not in name_offsets:
            name_offsets[name] = len(names)
            names.extend(name.encode("latin-1") + b"\0")
        return name_offsets[name]

    symbol_table = bytearray(SYMBOL.size)
    for symbol in ordered:
        number = section_numbers[symbol.section] if symbol.section else symbol.reserved_index
        symbol_table += SYMBOL.pack(name_offset(symbol.name), symbol.offset, symbol.size,
                                    symbol.binding << 4 | symbol.kind, 0, number)

    # (name, type, flags, size, link, info, alignment, entry size, contents)
    rows = [(s.name, s.type, s.flags, s.size, 0, 0, s.alignment, 0, s.data) for s in sections]
    rows.append((".symtab", SHT_SYMTAB, 0, len(symbol_table), symbol_table_number + 1, first_global, 4, SYMBOL.size,
                 bytes(symbol_table)))
    string_table_position = len(rows)
    rows.append((".strtab", SHT_STRTAB, 0, 0, 0, 0, 1, 0, b""))
    for section in sections:
        if section.relocations:
            entries = [(r.offset, symbol_numbers[r.symbol] << 8 | r.type, r.addend) for r in section.relocations]
            if addends_in_place:
                prefix, kind, size = ".rel", SHT_REL, SHORT_RELOCATION.size
                table = b"".join(SHORT_RELOCATION.pack(*entry[:2]) for entry in entries)
            else:
                prefix, kind, size = ".rela", SHT_RELA, RELOCATION.size
                table = b"".join(RELOCATION.pack(*entry) for entry in entries)
            rows.append((prefix + section.name, kind, 0, len(table), symbol_table_number, section_numbers[section], 4,
                         size, table))
    for row in rows:
        name_offset(row[0])
    rows[string_table_position] = (".strtab", SHT_STRTAB, 0, len(names), 0, 0, 1, 0, bytes(names))

    body = bytearray(FILE_HEADER.size)
    headers = bytearray(SECTION_HEADER.size)
    for name, kind, flags, size, link, info, alignment, entry_size, contents in rows:
        body += bytes(-len(body) % max(alignment, 4))
        headers += SECTION_HEADER.pack(name_offset(name), kind, flags, 0, len(body), size, link, info, alignment,
                                       entry_size)
        body += contents
    body += bytes(-len(body) % 4)
    identity = b"\x7fELF\x01\x01\x01" + bytes(9)                    # 32-bit, little-endian
    relocatable, arm = 1, 40
    FILE_HEADER.pack_into(body, 0, identity, relocatable, arm, 1, 0, 0, len(body), machine_flags, FILE_HEADER.size,
                          0, 0, SECTION_HEADER.size, len(rows) + 1, string_table_position + 1)
    write_if_changed(path, bytes(body + headers))
