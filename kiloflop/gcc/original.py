"""GCC's objects, rewritten for the original linker: the opposite of objects.py.

    what it is                                  GCC                         the original linker
    what a relocation adds to an address        in the place it is for      beside the relocation
    a call, a jump                              two kinds of relocation     one kind
    the list of static constructors             .init_array                 .ctor
    an inline function                          a section in a group        a weak function, no groups
    a constructor's second name                 as large as the first       of size 0, or it counts twice
"""
from __future__ import annotations

import struct
from pathlib import Path

from kiloflop.errors import UserError
from kiloflop.formats.elf import (
    SHF_EXECUTE,
    SHF_WRITE,
    SHT_NOBITS,
    SHT_PROGBITS,
    ObjectFile,
    Relocation,
    Section,
    Symbol,
    SymbolKind,
)
from kiloflop.gcc.objects import ADDRESS, ARM_BRANCH, ARM_CALL, ARM_JUMP

LIST_ENTRY = 38                         # in .init_array: an address, or not, as the system likes. Here it is one
SHF_GROUP = 0x200


def read_gcc_object(path: Path) -> ObjectFile:
    """The object as if the original compiler had made it, but for its code."""
    made = ObjectFile.read(path)
    sections = [section for section in made.sections if section.is_loaded]
    for section in sections:
        section.name, section.flags = original_name(section), section.flags & ~SHF_GROUP
        section.type = SHT_NOBITS if section.type == SHT_NOBITS else SHT_PROGBITS
        section.relocations = [with_addend(section, relocation, path) for relocation in section.relocations]
    symbols = [symbol for symbol in made.symbols if symbol.section is None or symbol.section in sections]
    seen = set()
    for symbol in symbols:
        if symbol.section and symbol.size and symbol.kind in (SymbolKind.OBJECT, SymbolKind.FUNCTION):
            place = symbol.section, symbol.offset
            symbol.size = 0 if place in seen else symbol.size
            seen.add(place)
    return ObjectFile(0, sections, [symbol for symbol in symbols if symbol.kind != SymbolKind.FILE])


def original_name(section: Section) -> str:
    if section.name.startswith(".init_array"):
        return ".ctor"
    if section.flags & SHF_EXECUTE:
        return ".text"
    if section.type == SHT_NOBITS:
        return ".bss"
    return ".data" if section.flags & SHF_WRITE else ".rodata"


def with_addend(section: Section, relocation: Relocation, path: Path) -> Relocation:
    """Move what the relocation adds out of its place."""
    word, = struct.unpack_from("<I", section.data, relocation.offset)
    if relocation.type in (ADDRESS, LIST_ENTRY):
        return Relocation(relocation.offset, ADDRESS, relocation.symbol, word - (word >> 31 << 32))
    if relocation.type in (ARM_CALL, ARM_JUMP):
        distance = word & 0xFFFFFF
        return Relocation(relocation.offset, ARM_BRANCH, relocation.symbol, (distance - (distance >> 23 << 24)) * 4)
    raise UserError(f"{path}: GCC made a relocation of kind {relocation.type}, which the original linker doesn't know.",
                    "Please report it, with the source.")


def rename_for_original(made: ObjectFile, runtime: dict[str, str], defined: set[str]) -> dict[str, str]:
    """Give what the object uses the names that the original compiler has for it. `runtime` has its functions for
    arithmetic by GCC's names. The type of a size, size_t, is `j` in GCC's names and `m` in the original's, so a name
    that is missing is looked up without that difference. `defined` are all names there are. Returns what changed."""
    alike: dict[str, set[str]] = {}
    for name in defined:
        if name.startswith("_Z"):
            alike.setdefault(name.replace("m", "j"), set()).add(name)
    renamed = {}
    for symbol in used_from_elsewhere(made):
        if symbol.name in defined:
            continue
        others = alike.get(symbol.name.replace("m", "j"), set())
        new_name = runtime.get(symbol.name) or (next(iter(others)) if len(others) == 1 else None)
        if new_name:
            renamed[symbol.name] = symbol.name = new_name
    return renamed


def used_from_elsewhere(made: ObjectFile) -> list[Symbol]:
    return [symbol for symbol in made.symbols if symbol.section is None and symbol.name and not symbol.reserved_index]
