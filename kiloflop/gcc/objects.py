"""Objects of the original compiler, rewritten for GNU ld.

Both linkers read ELF files, but the Metrowerks tools leave out or spell differently what GNU ld needs to know.
"""
from __future__ import annotations

import struct
from bisect import bisect_right
from pathlib import Path

from kiloflop.formats.elf import SHF_EXECUTE, Binding, ObjectFile, Relocation, Section, SymbolKind, write_object

EABI_VERSION_5 = 0x05000000             # GNU ld refuses to mix objects with this mark and objects without it

# Kinds of relocation: what the linker writes into a place, and how.
ADDRESS = 2                             # a 32-bit address
ARM_BRANCH = 1                          # Metrowerks' one kind for every `b` and `bl`, where GNU ld has these two:
ARM_CALL, ARM_JUMP = 28, 29
THUMB_CALL = 10


def write_for_gnu(compiled: ObjectFile, path: Path) -> None:
    drop_repeated_symbols(compiled)
    for section in compiled.sections:
        section.alignment = max(section.alignment, 4)       # as the original linker takes it
        put_addends_in_place(section)
    mark_thumb_functions(compiled)
    for symbol in compiled.symbols:
        if symbol.section is None and not symbol.reserved_index:
            symbol.binding = Binding.GLOBAL                 # dsd writes "weak", which GNU ld lets be missing
        elif symbol.binding in (Binding.MULTIPLE, Binding.ANY):
            symbol.binding = Binding.WEAK                   # the standard's way to say "keep one of them"
    write_object(path, compiled.sections, compiled.symbols, EABI_VERSION_5, addends_in_place=True)


def drop_repeated_symbols(compiled: ObjectFile) -> None:
    """The Metrowerks assembler can list one label twice, which GNU ld takes for two definitions."""
    first = {}
    for symbol in compiled.symbols:
        is_label = symbol.is_named and symbol.section and symbol.binding != Binding.LOCAL
        first.setdefault((symbol.name, symbol.section, symbol.offset) if is_label else symbol, symbol)
    for section in compiled.sections:
        for relocation in section.relocations:
            symbol = relocation.symbol
            relocation.symbol = first.get((symbol.name, symbol.section, symbol.offset), symbol)
    compiled.symbols = list(first.values())


def put_addends_in_place(section: Section) -> None:
    """Write what each relocation adds to the address into the place it is for. Metrowerks has that number beside the
    relocation, and GNU ld doesn't look there on ARM."""
    data = bytearray(section.data)
    relocations = []
    for relocation in section.relocations:
        place, kind, addend = relocation.offset, relocation.type, relocation.addend
        if kind == ADDRESS:
            struct.pack_into("<i", data, place, addend)
        elif kind == ARM_BRANCH:
            instruction = int.from_bytes(data[place:place + 4], "little")
            struct.pack_into("<I", data, place, instruction & 0xFF000000 | addend >> 2 & 0xFFFFFF)
            is_call = instruction >> 24 == 0xEB or instruction >> 25 == 0b1111101       # bl, blx
            kind = ARM_CALL if is_call else ARM_JUMP
        elif kind == THUMB_CALL:
            first, second = struct.unpack_from("<HH", data, place)
            struct.pack_into("<HH", data, place, first & 0xF800 | addend >> 12 & 0x7FF,
                             second & 0xF800 | addend >> 1 & 0x7FF)
        else:
            raise ValueError(f"{section.name} has a relocation of kind {kind}")
        relocations.append(Relocation(place, kind, relocation.symbol, addend))
    section.data, section.relocations = bytes(data), relocations


def mark_thumb_functions(compiled: ObjectFile) -> None:
    """Make the address of each Thumb function odd: that is how GNU ld knows to switch the CPU's mode for a call. In a
    Metrowerks object, only a `$t` mark before the code says that it is Thumb."""
    marks: dict[Section, list[tuple[int, str]]] = {}
    for symbol in compiled.symbols:
        if symbol.is_mapping and symbol.section:
            marks.setdefault(symbol.section, []).append((symbol.offset, symbol.name[1]))
    for symbol in compiled.symbols:
        section = symbol.section
        if section is None or not symbol.is_named or not section.flags & SHF_EXECUTE:
            continue
        before = sorted(marks.get(section, []))
        index = bisect_right(before, (symbol.offset, "~"))
        kind = before[index - 1][1] if index else "a"
        if kind != "d" and (symbol.kind == SymbolKind.FUNCTION or symbol.binding != Binding.LOCAL):
            symbol.kind = SymbolKind.FUNCTION               # a label in assembly has no kind of its own
            symbol.offset |= kind == "t"
