"""Marks around the tables in Thumb code, for objdiff.

The compiler puts the table of a `switch` right after the code that reads it, and doesn't say so. objdiff would show it
as instructions. ELF has marks for this, which are symbols: `$d` where data starts, and `$t` where Thumb code goes on.
The linker and the game don't need them.

The code before such a table is always the same, but for the register that holds the case:

    cmp  r0, #last case
    bhi  default                or, if that is too far for it:   bls the next line but one;  b default
    add  r0, r0, r0             a row of the table is an s16: how far to jump
    add  r0, pc
    ldrh r0, [r0, #6]
    lsl  r0, r0, #16
    asr  r0, r0, #16
    add  pc, r0
"""
from __future__ import annotations

import re
import struct

from kiloflop.formats.elf import SHF_EXECUTE, Binding, Section, Symbol


def table_reader(register: int) -> bytes:
    """The pattern of that code for one register. Its only group is the number of the last case."""
    twice = register << 3 | register
    compare = re.escape(bytes([0x28 | register]))
    to_default = rb"(?:.\xd8|.\xd9.[\xe0-\xe7])"
    look_up = struct.pack("<6H", 0x1800 | register << 6 | twice, 0x4478 | register, 0x88C0 | twice, 0x0400 | twice,
                          0x1400 | twice, 0x4487 | register << 3)
    return rb"(.)" + compare + to_default + re.escape(look_up)


TABLE_READER = re.compile(b"|".join(table_reader(register) for register in range(8)), re.S)


def switch_table_marks(section: Section) -> list[Symbol]:
    marks = []
    for code in TABLE_READER.finditer(section.data if section.flags & SHF_EXECUTE else b""):
        last_case = code[code.lastindex][0]
        end_of_table = code.end() + 2 * (last_case + 1)
        marks += [Symbol("$d", section, code.end(), binding=Binding.LOCAL),
                  Symbol("$t", section, end_of_table, binding=Binding.LOCAL)]
    return marks
