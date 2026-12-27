"""How the ROM's code uses the tables that it reads: the width of each load, the distance between two entries, and who
else gets the address. tables.py makes types of it.

This follows addresses through the registers of a function, from its first instruction to its last. A place that several
jumps lead to gets the registers of the first one, and a jump back changes nothing. That is enough here: a table's
address is loaded right before it is used, and a wrong guess would show up in the source at once."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from kiloflop.matching.code import Constant, Instruction, Memory, Shifted, instructions
from kiloflop.matching.rom import Address, Function, Rom

LOADS = {"ldr": ("s32", 4), "ldrh": ("u16", 2), "ldrsh": ("s16", 2), "ldrb": ("u8", 1), "ldrsb": ("s8", 1)}
ARGUMENTS = ("r0", "r1", "r2", "r3")
LOST_IN_CALL = (*ARGUMENTS, "r12", "lr")
DEEPEST = 2                             # calls to follow an address into


@dataclass(frozen=True)
class Access:
    function: Address
    offset: int                         # from the start of what is read, for the first entry
    type: str
    size: int
    step: int                           # between two entries, 0 when nothing is multiplied


@dataclass
class Uses:
    """What the code does with the address of one thing."""
    reads: list[Access] = field(default_factory=list)
    copied_by: set[Address] = field(default_factory=set)    # onto the stack: the first value of a local variable
    passed_to: set[str] = field(default_factory=set)
    limits: set[int] = field(default_factory=set)           # numbers that something near it is compared with


@dataclass(frozen=True)
class Pointer:
    object: Address
    offset: int = 0
    step: int = 0


@dataclass(frozen=True)
class Number:
    value: int


@dataclass(frozen=True)
class Multiple:
    """An unknown number times `of`."""
    of: int


@dataclass(frozen=True)
class Loaded:
    """What was read from an object."""
    object: Address


State = dict[str, Pointer | Number | Multiple | Loaded]


class Reader:
    """`header_data` has where each copy of a header's constants starts, and where it ends."""

    def __init__(self, rom: Rom, header_data: dict[Address, int]):
        self.rom, self.header_data = rom, header_data
        self.uses: dict[Address, Uses] = defaultdict(Uses)
        self.reached: dict[Address, set[Address]] = defaultdict(set)    # what is read by its distance from such a copy
        self.done = set()

    def read(self, function: Function, given: State | None = None, depth: int = 0) -> None:
        key = function.place, tuple(sorted((given or {}).items()))
        if key in self.done:
            return
        self.done.add(key)
        state, arriving, limit, is_reached = dict(given or {}), {}, 0, True
        for step in instructions(self.rom, function):
            if not is_reached:
                state = dict(arriving.get(step.address, {}))
            is_reached = not step.ends_here
            if step.name == "add" and step.operands[0] == "pc":     # a switch: the jumps of its cases follow
                is_reached = not step.cases
                for place in step.cases or range(step.address + 4, step.address + 4 * limit + 12, 4):
                    arriving.setdefault(place, dict(state))
            elif step.name == "cmp":
                limit = step.operands[1] if isinstance(step.operands[1], int) else 0
                for held in state.values():
                    if isinstance(held, Pointer) and limit:
                        self.uses[held.object].limits.add(limit)
            elif step.is_call:
                self.call(function, step, state, depth)
            elif step.goes_to is not None:
                arriving.setdefault(step.goes_to, dict(state))
            else:
                self.take(function, step, state)

    def call(self, function: Function, step: Instruction, state: State, depth: int) -> None:
        callee = self.rom.functions.get(self.rom.references.get((function.module, step.address)))
        passed = {register: state[register] for register in ARGUMENTS if isinstance(state.get(register), Pointer)}
        for pointer in passed.values():
            self.uses[pointer.object].passed_to.add(callee.name if callee else "a virtual function")
        if passed and callee and depth < DEEPEST:
            self.read(callee, passed, depth + 1)
        for register in LOST_IN_CALL:
            state.pop(register, None)

    def take(self, function: Function, step: Instruction, state: State) -> None:
        """One instruction that is no jump: note what it reads, and what its register holds afterwards."""
        if step.name.startswith(("str", "stm", "push", "tst", "teq", "cmn", "pop", "bx")):
            if step.name.startswith("str") and isinstance(step.operands[-1], Memory):
                held = state.get(step.operands[0])
                if step.operands[-1].base == "sp" and isinstance(held, Loaded):
                    self.uses[held.object].copied_by.add(function.place)
            return
        if step.name == "ldm":
            if isinstance(held := state.get(step.operands[0]), Pointer):
                self.uses[held.object].copied_by.add(function.place)
            for register in step.written:
                state.pop(register, None)
            return
        result = self.load(function, step, state) if step.name in LOADS else calculated(step, state, self.uses)
        if not step.operands or not isinstance(target := step.operands[0], str):
            return
        if result is None:
            state.pop(target, None)
        else:
            state[target] = result

    def load(self, function: Function, step: Instruction, state: State) -> Pointer | Number | Loaded | None:
        place = step.operands[-1]
        if isinstance(place, Constant):
            address = function.module, place.address
            if address in self.rom.references:
                return Pointer(self.rom.references[address])
            return Number(self.rom.word(address))
        if not isinstance(place, Memory):
            return None
        kind, size = LOADS[step.name]
        for one, other in ((place.base, place.index), (place.index, place.base)):
            held = state.get(one)
            if not isinstance(held, Pointer):
                continue
            pointer = self.real_object(function, held, place.offset)
            distance = pointer.step or place.after
            if place.index and not distance and (one == place.base or not place.shift):
                multiple = state.get(other)
                distance = (multiple.of if isinstance(multiple, Multiple) else 1) << (
                    place.shift if one == place.base else 0)
            self.uses[pointer.object].reads.append(
                Access(function.place, pointer.offset + place.offset, kind, size, distance))
            if place.after:
                state[one] = Pointer(pointer.object, pointer.offset, place.after)
            return None if distance else Loaded(pointer.object)
        return None

    def real_object(self, function: Function, pointer: Pointer, offset: int) -> Pointer:
        """The compiler can reach all constants of a file from the first, and then the place says what is meant."""
        end = self.header_data.get(pointer.object)
        module, start = pointer.object
        place = start + pointer.offset + offset
        if end is None or place < end:
            return pointer
        begin = max(end, *(mark for mark in self.rom.marks[module] if mark <= place))
        self.reached[module, begin].add(function.place)
        return Pointer((module, begin), start + pointer.offset - begin, pointer.step)


def calculated(step: Instruction, state: State, uses: dict[Address, Uses]) -> Pointer | Number | Multiple | None:
    operands = step.operands
    if len(operands) == 2 and step.name in ("add", "sub", "lsl"):   # Thumb code names a register once
        operands = operands[0], *operands
    match step.name, operands:
        case "mov", (_, str(source)):
            held = state.get(source)
            return None if isinstance(held, Loaded) else held
        case "mov", (_, int(value)):
            return Number(value)
        case "lsl", (_, str(source), int(amount)):
            return Multiple(multiple_of(state.get(source)) << amount)
        case "add", (target, str(source), int(value)):
            held = state.get(source)
            if not isinstance(held, Pointer):
                return held if isinstance(held, Multiple) else None
            if target == source and not held.step and uses[held.object].reads:      # it goes on to the next entry
                return Pointer(held.object, held.offset, value)
            return Pointer(held.object, held.offset + value, held.step)
        case "add", (_, str(source), str() | Shifted() as other):
            register, shift = (other.register, other.amount) if isinstance(other, Shifted) else (other, 0)
            if isinstance(other, Shifted) and other.how != "lsl":
                return None
            left, right = state.get(source), state.get(register)
            if isinstance(left, Pointer):
                return Pointer(left.object, left.offset, multiple_of(right) << shift)
            if isinstance(right, Pointer) and not shift:
                return Pointer(right.object, right.offset, multiple_of(left))
            return Multiple(multiple_of(left) * (1 + (1 << shift))) if source == register else None
        case ("mla" | "smlabb"), (_, str(one), str(other), str(added)):
            held = state.get(added)
            return Pointer(held.object, held.offset, factor(state, one, other)) if isinstance(held, Pointer) else None
        case ("mul" | "smulbb"), (_, str(one), str(other)):
            return Multiple(of) if (of := factor(state, one, other)) else None
    return None


def multiple_of(held: object) -> int:
    return held.of if isinstance(held, Multiple) else 1


def factor(state: State, *registers: str) -> int:
    return next((held.value for register in registers if isinstance(held := state.get(register), Number)), 0)
