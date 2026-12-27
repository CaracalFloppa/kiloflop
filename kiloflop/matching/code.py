"""The instructions of a function of the ROM, taken apart.

capstone does the decoding. What comes out here is only what the commands need: an instruction's name, its condition,
and operands that Python's `match` can look into:

    addne r0, r1, r2, lsl #3    Instruction("add", "ne", ("r0", "r1", Shifted("r2", "lsl", 3)))
    ldrh  r0, [r4, #0x12]       Instruction("ldrh", "", ("r0", Memory("r4", offset=0x12)))
    lsl   r0, r1, #2            Instruction("lsl", "", ("r0", "r1", 2))
    ldr   r0, [pc, #0x40]       Instruction("ldr", "", ("r0", Constant(0x02123546)))

Two things stand between a function's instructions that are none: the constants behind the code, which `ldr` reads, and
in Thumb code the table of a `switch`.
"""
from __future__ import annotations

import re
import struct
from collections.abc import Iterator
from dataclasses import dataclass, replace
from functools import cache

from kiloflop.errors import UserError
from kiloflop.matching.rom import Function, Rom

CONDITIONS = ("", "eq", "ne", "hs", "lo", "mi", "pl", "vs", "vc", "hi", "ls", "ge", "lt", "gt", "le", "")
SHIFTS = {1: "asr", 2: "lsl", 3: "lsr", 4: "ror"}       # by a number. The others are by a register
REGISTERS = {"sb": "r9", "sl": "r10", "fp": "r11", "ip": "r12"}         # capstone's names -> one form for all


@dataclass(frozen=True)
class Shifted:
    register: str
    how: str
    amount: int


@dataclass(frozen=True)
class Memory:
    base: str
    offset: int = 0
    index: str | None = None
    shift: int = 0                      # of the index, to the left
    after: int = 0                      # what is added to the base when this is done


@dataclass(frozen=True)
class Constant:
    """A place behind the code, or a table that is read from there."""
    address: int


Operand = str | int | Shifted | Memory | Constant


@dataclass(frozen=True)
class Instruction:
    address: int
    size: int
    name: str
    condition: str
    operands: tuple[Operand, ...]
    sets_flags: bool
    text: str
    cases: tuple[int, ...] = ()         # where the jump of a Thumb `switch` can lead, in the order of its table

    @property
    def goes_to(self) -> int | None:
        """The address that a branch or a call names."""
        if self.name in ("b", "bl", "blx") and isinstance(self.operands[0], int):
            return self.operands[0]
        return None

    @property
    def is_call(self) -> bool:
        return self.name in ("bl", "blx")

    @property
    def ends_here(self) -> bool:
        """The next instruction is never reached from this one."""
        if self.condition or self.is_call:
            return False
        return self.name in ("b", "bx") or (self.name in ("pop", "ldm", "add", "mov", "ldr") and "pc" in self.written)

    @property
    def written(self) -> tuple[Operand, ...]:
        return self.operands if self.name == "pop" else self.operands[1:] if self.name == "ldm" else self.operands[:1]


def instructions(rom: Rom, function: Function) -> tuple[Instruction, ...]:
    return decode(rom.bytes(function.place, function.size), function.address, function.is_thumb)


@cache
def decode(code: bytes, address: int, is_thumb: bool) -> tuple[Instruction, ...]:
    return tuple(decoded(code, address, is_thumb))


def decoded(code: bytes, start: int, is_thumb: bool) -> Iterator[Instruction]:
    decoder = open_capstone(is_thumb)
    constants: set[int] = set()
    address, end, step = start, start + len(code), 2 if is_thumb else 4
    last_case = None                                        # of a Thumb `switch`, counted from the first
    while address < end:
        if address in constants:
            address += 4
            continue
        found = next(decoder.disasm(code[address - start:address - start + 4], address, 1), None)
        if found is None:                                   # data that nothing here reads
            address += step
            continue
        instruction = take_apart(found, is_thumb)
        constants |= {operand.address for operand in instruction.operands if isinstance(operand, Constant)}
        address += found.size
        match instruction.name, instruction.operands:
            case "cmp", (_, number):
                last_case = number if isinstance(number, int) else None
            case "sub", (_, int(first)) if last_case is not None:       # the first case isn't 0
                last_case -= first
        if is_thumb and instruction.name == "add" and instruction.operands[0] == "pc":
            table, address = address, end_of_table(code, start, address, last_case)
            rows = struct.unpack_from(f"<{(address - table) // 2}h", code, table - start)
            instruction = replace(instruction, cases=tuple(table + 2 + row for row in rows))
        yield instruction


def end_of_table(code: bytes, start: int, table: int, last_case: int | None) -> int:
    """A Thumb `switch` jumps by the s16 of its case, counted from the table's second row. The comparison before it says
    how many rows there are. Without one, the nearest case does, though the `default` can stand in front of that."""
    place, end = table, start + len(code)
    if last_case is not None and last_case >= 0:
        end = min(end, table + 2 * (last_case + 1))
    while place < end:
        row = int.from_bytes(code[place - start:place - start + 2], "little", signed=True)
        if row >= 0:
            end = min(end, table + 2 + row)
        place += 2
    return end


def take_apart(found, is_thumb: bool) -> Instruction:
    operands: list[Operand] = []
    for operand in found.operands:
        if operand.type == 1:                               # capstone's ARM_OP_REG, ARM_OP_IMM and ARM_OP_MEM
            register = register_name(found, operand.reg)
            how, amount = SHIFTS.get(operand.shift.type), operand.shift.value
            if operand.shift.type and how is None:          # by another register
                operands += [Shifted(register, "by a register", 0)]
            elif how is None:
                operands.append(register)
            elif found.insn_name() == how:                  # `lsl r0, r1, #2` is a `mov` with a shift in ARM code
                operands += [register, amount]
            else:
                operands.append(Shifted(register, how, amount))
        elif operand.type == 2:
            operands.append(operand.imm)
        elif operand.type == 3:
            operands.append(memory(found, operand, is_thumb))
    if len(operands) > 2 and isinstance(operands[-2], Memory) and isinstance(operands[-1], int):
        place = operands[-2]
        operands[-2:] = [Memory(place.base, place.offset, place.index, place.shift, operands[-1])]
    text = re.sub(r"\b(?:sb|sl|fp|ip)\b", lambda name: REGISTERS[name[0]], found.op_str)
    return Instruction(found.address, found.size, found.insn_name(), CONDITIONS[found.cc], tuple(operands),
                       found.update_flags, f"{found.mnemonic} {text}".rstrip())


def memory(found, operand, is_thumb: bool) -> Memory | Constant:
    base, shift = register_name(found, operand.mem.base), operand.shift.value if operand.shift.type == 2 else 0
    if operand.mem.index:
        return Memory(base, 0, register_name(found, operand.mem.index), shift)
    if base == "pc":
        here = found.address + 4 & ~3 if is_thumb else found.address + 8
        return Constant(here + operand.mem.disp)
    return Memory(base, operand.mem.disp)


def register_name(found, number: int) -> str:
    name = found.reg_name(number)
    return REGISTERS.get(name, name)


@cache
def open_capstone(is_thumb: bool):
    """Only these commands need capstone, so only they ask for it."""
    try:
        import capstone
    except ImportError:
        raise UserError("`kiloflop match` needs capstone, which reads the ROM's instructions.",
                        "Run: pip install capstone==5.0.9\nFor everybody who works on the game, write "
                        "kiloflop[match] in place of kiloflop in requirements.txt.") from None
    decoder = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB if is_thumb else capstone.CS_MODE_ARM)
    decoder.detail = True
    return decoder
