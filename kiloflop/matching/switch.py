"""`kiloflop match switch FUNCTION`: a function that only turns numbers into another number, as C++.

Games have many of them: which shop sells this item, which picture belongs to this animal. The compiler turns a large
`switch` into a maze of comparisons and jumps, in which nobody finds the cases again by eye. So this runs the function,
for every number there is, and writes down where each one arrives.

It needs only a few runs for that. A run notes with which numbers it compared the argument, and between two such points
all numbers go the same way. So one run for each stretch between them says it for all.

The cases come out in the ROM's order, which is the order in the source. When a `case` has a `switch` on another
argument inside, that is found in the same way. A number can also be a member of what an argument points to. Functions
that call others, change memory or read tables are not for this.
"""
from __future__ import annotations

import itertools
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

from kiloflop.checks.text import COMMENT
from kiloflop.errors import UserError
from kiloflop.matching.code import Constant, Instruction, Memory, Shifted, instructions
from kiloflop.matching.rom import Function, Rom, hexadecimal

ARGUMENTS = ("r0", "r1", "r2", "r3")
WRAP = 1 << 32
HALF = 1 << 31
MEMBER_TYPES = {"ldr": "s32", "ldrh": "u16", "ldrsh": "s16", "ldrb": "u8", "ldrsb": "s8"}
MOST_STEPS = 2000                       # of one run
MOST_RUNS = 5000                        # of one function. Those that calculate need another one for each number
LONGEST_TABLE = 1 << 16                 # rows of jumps
MOST_LABELS = 64                        # that a stretch of numbers gets. A longer one is an `if`
Point = tuple[str, int]                 # an argument, and a number from which on it goes another way


@dataclass(frozen=True)
class Sum:
    """An argument, or a member that it points to, or the address of something, and what was added to it."""
    of: str
    plus: int = 0
    is_input: bool = True


Value = int | Sum


@dataclass(frozen=True)
class Return:
    block: int                          # where the last jump before it led
    address: int
    value: Value


@dataclass(frozen=True)
class Switch:
    block: int
    address: int
    argument: str
    cases: tuple[tuple[tuple[tuple[int, int], ...], Return | Switch], ...]      # each with its stretches of numbers


Tree = Return | Switch


class CannotFollow(Exception):
    """Why the function isn't one that only turns numbers into another."""


class Astray(Exception):
    """This number leads out of a table of jumps. The compiler may do that to one that is too small for an `int` once
    the first case is subtracted, so the source doesn't say anything about it."""


class NeedsArgument(Exception):
    def __init__(self, argument: str, block: int, address: int):
        super().__init__(argument)
        self.argument, self.block, self.address = argument, block, address


class Run:
    """One way through the function, with a number for each argument in `chosen`."""

    def __init__(self, rom: Rom, function: Function, code: dict[int, Instruction], chosen: dict[str, int]):
        self.rom, self.function, self.code, self.chosen = rom, function, code, chosen
        self.registers: dict[str, Value] = {register: Sum(register) for register in ARGUMENTS}
        self.flags: tuple[bool, bool, bool, bool] | None = None         # negative, zero, carry, overflow
        self.points: set[Point] = set()
        self.alone: set[Point] = set()              # around numbers that were calculated with, not only compared
        self.address = self.block = function.address

    def result(self) -> Return:
        for _ in range(MOST_STEPS):
            step = self.code.get(self.address)
            if step is None:
                raise CannotFollow(f"it goes to 0x{self.address:08x}, where it has no instruction")
            if step.condition and not self.holds(step.condition):
                self.address += step.size
                continue
            if self.returns(step):
                return Return(self.block, step.address, self.registers.get("r0", 0))
            target = self.take(step)
            self.address = step.address + step.size if target is None else target
            if target is not None:
                self.block = target
        raise CannotFollow("it doesn't come to an end")

    @staticmethod
    def returns(step: Instruction) -> bool:
        return step.name == "bx" and step.operands == ("lr",) or step.name in ("pop", "ldm") and "pc" in step.written

    def take(self, step: Instruction) -> int | None:
        """Do what the instruction says. Returns where it jumps to."""
        match step.name, step.operands:
            case "b", (int(target),):
                return target
            case "push" | "pop" | "nop", _:
                return None
            case "cmp", (left, right):
                self.compare(self.value(left), self.number(right))
                return None
            case ("mov" | "mvn" | "ldr" | "ldrh" | "ldrb" | "ldrsh" | "ldrsb"), (str(target), source):
                result = self.loaded(step, source) if step.name.startswith("ldr") else self.value(source)
                if step.name == "mvn":
                    result = ~self.number(result) % WRAP
            case ("add" | "sub" | "rsb" | "and" | "lsl" | "lsr" | "asr"), (str(target), *sources):
                left, right = sources if len(sources) == 2 else (target, sources[0])
                left = step.address + (4 if self.function.is_thumb else 8) if left == "pc" else self.value(left)
                right = step.address + 4 if right == "pc" else self.value(right)
                if step.sets_flags and step.name == "sub":
                    self.compare(left, self.number(right))
                result = self.calculated(step.name, left, right)
            case _:
                raise CannotFollow(f"it has `{step.text}`")
        if step.sets_flags and step.name != "sub":
            self.compare(result, 0)
        if target == "pc":
            result = self.number(result)
            if not 0 <= result - step.address < LONGEST_TABLE:
                raise Astray
            return result
        self.registers[target] = result
        return None

    def calculated(self, name: str, left: Value, right: Value) -> Value:
        if isinstance(left, Sum) and name in ("add", "sub") and isinstance(right, int):
            return replace(left, plus=(left.plus + (right if name == "add" else -right)) % WRAP)
        if isinstance(right, Sum) and name == "add" and isinstance(left, int):
            return replace(right, plus=(right.plus + left) % WRAP)
        left, right = self.number(left), self.number(right)
        match name:
            case "add":
                result = left + right
            case "sub":
                result = left - right
            case "rsb":
                result = right - left
            case "and":
                result = left & right
            case "lsl":
                result = left << right if right < 32 else 0
            case "lsr":
                result = left >> right
            case "asr":
                result = (left ^ HALF) - HALF >> right
        return result % WRAP

    def value(self, operand: object) -> Value:
        match operand:
            case int():
                return operand % WRAP
            case Sum():
                return operand
            case str():
                if operand not in self.registers:
                    raise CannotFollow(f"it uses {operand}, which has no value yet")
                return self.registers[operand]
            case Shifted(register, how, amount) if how in ("lsl", "lsr", "asr"):
                return self.calculated(how, self.value(register), amount)
        raise CannotFollow(f"it uses {operand}")

    def number(self, operand: object) -> int:
        """The value as a number. What comes of it is only true for this one, and not for its neighbours."""
        value = self.value(operand)
        if isinstance(value, int):
            return value
        chosen = self.choose(value)
        self.alone |= {(value.of, chosen), (value.of, (chosen + 1) % WRAP)}
        return (chosen + value.plus) % WRAP

    def choose(self, value: Sum) -> int:
        if not value.is_input:
            raise CannotFollow(f"it calculates with the address of {value.of}")
        if value.of not in self.chosen:
            raise NeedsArgument(value.of, self.block, self.address)
        return self.chosen[value.of]

    def compare(self, left: Value, right: int) -> None:
        if isinstance(left, Sum):
            chosen = self.choose(left)
            self.points |= {(left.of, (point - left.plus) % WRAP) for point in (0, right, right + 1, HALF)}
            left = (chosen + left.plus) % WRAP
        difference = (left - right) % WRAP
        signs = left >= HALF, right >= HALF, difference >= HALF
        self.flags = signs[2], difference == 0, left >= right, signs[0] != signs[1] and signs[2] != signs[0]

    def holds(self, condition: str) -> bool:
        if self.flags is None:
            raise CannotFollow("it has a condition before any comparison")
        negative, zero, carry, overflow = self.flags
        return {"eq": zero, "ne": not zero, "hs": carry, "lo": not carry, "mi": negative, "pl": not negative,
                "vs": overflow, "vc": not overflow, "hi": carry and not zero, "ls": not carry or zero,
                "ge": negative == overflow, "lt": negative != overflow, "gt": not zero and negative == overflow,
                "le": zero or negative != overflow}[condition]

    def loaded(self, step: Instruction, source: object) -> Value:
        """From behind the code, a constant or a row of a Thumb `switch`, or a member of what an argument points to."""
        match source:
            case Constant(address):
                place = self.function.module, address
                if place in self.rom.references:
                    return Sum(self.rom.name(self.rom.references[place]), is_input=False)
            case Memory(base, offset, None, _, 0) if isinstance(self.registers.get(base), int):
                address = (self.registers[base] + offset) % WRAP
            case Memory(base, offset, None, _, 0) if self.registers.get(base) in map(Sum, ARGUMENTS):
                return Sum(f"*(const {MEMBER_TYPES[step.name]} *)({argument_name(base)} + {hexadecimal(offset)})")
            case _:
                raise CannotFollow(f"it reads memory: `{step.text}`")
        if not self.function.address <= address < self.function.end:
            raise CannotFollow(f"it reads memory: `{step.text}`")
        size = {"ldr": 4, "ldrh": 2, "ldrsh": 2}.get(step.name, 1)
        contents = self.rom.bytes((self.function.module, address), size)
        return int.from_bytes(contents, "little", signed=step.name in ("ldrsh", "ldrsb")) % WRAP


def follow(rom: Rom, function: Function) -> Tree:
    code = {step.address: step for step in instructions(rom, function)}
    if call := next((step for step in code.values() if step.is_call), None):
        raise CannotFollow(f"it calls another function: `{call.text}`")

    runs = itertools.count()

    def explore(chosen: dict[str, int]) -> tuple[Tree | None, set[Point]]:
        if next(runs) == MOST_RUNS:
            raise CannotFollow("it calculates, so it goes another way for each number")
        run = Run(rom, function, code, chosen)
        try:
            return run.result(), run.points | run.alone
        except Astray:
            return None, run.points                 # its neighbours go astray with it
        except NeedsArgument as need:
            argument, block, address = need.argument, need.block, need.address
        waiting, results = [0], {}
        elsewhere = run.points | run.alone                         # for the arguments that are chosen already
        while waiting:
            if (number := waiting.pop()) in results:
                continue
            results[number], found = explore({**chosen, argument: number})
            waiting += [point for name, point in found if name == argument and point not in results]
            elsewhere |= {(name, point) for name, point in found if name != argument}
        stretches: dict[Tree, list[tuple[int, int]]] = {}
        starts = sorted(results)
        for start, end in zip(starts, [*starts[1:], WRAP], strict=True):
            if results[start] is None:
                continue
            of_result = stretches.setdefault(results[start], [])
            if of_result and of_result[-1][1] == start:
                of_result[-1] = of_result[-1][0], end
            else:
                of_result.append((start, end))
        cases = sorted(((tuple(ranges), result) for result, ranges in stretches.items()),
                       key=lambda case: (case[1].block, case[1].address))
        return Switch(block, address, argument, tuple(cases)) if cases else None, elsewhere

    tree = explore({})[0]
    if tree is None:
        raise CannotFollow("every number leads out of a table of jumps")
    return tree


def read_enumerators(path: Path) -> dict[int, str]:
    """The names that the enums in a header give to numbers."""
    names: dict[int, str] = {}
    text = re.sub(COMMENT, " ", path.read_text(encoding="utf-8"), flags=re.S)
    for body in re.findall(r"\benum\b[^;{]*\{([^}]*)\}", text):
        number = -1
        for name, value in re.findall(r"(\w+)\s*(?:=\s*(-?\w+)\s*)?(?:,|$)", body.strip()):
            try:
                number = int(value, 0) if value else number + 1
            except ValueError:                              # another enumerator, or something to calculate
                continue
            names.setdefault(number, name)
    return names


class Writer:
    """Writes a tree as C++. `names` has the enumerators for an argument, `a0` to `a3`, or for `result`."""

    def __init__(self, names: dict[str, dict[int, str]]):
        self.names = names

    def lines(self, tree: Tree, indent: str = "    ", after: Tree | None = None) -> Iterator[str]:
        """`after` is what comes behind the `switch` around this. Its case leaves with `break` to get there: a `return`
        of the same number would be code of its own."""
        if tree == after:
            yield f"{indent}break;"
            return
        if isinstance(tree, Return):
            yield f"{indent}return {self.returned(tree.value)};"
            return
        argument = argument_name(tree.argument)
        default = max(tree.cases, key=lambda case: max(end - start for start, end in case[0]))
        cases = [case for case in tree.cases if case is not default]
        for ranges, result in cases:
            if any(end - start > MOST_LABELS for start, end in ranges):
                tests = [between(argument, *each) for each in ranges]
                yield f"{indent}if ({' || '.join(tests) if len(tests) > 1 else without_brackets(tests[0])}) {{"
                yield from self.lines(result, indent + "    ")
                yield f"{indent}}}"
        labelled = [(ranges, result) for ranges, result in cases
                    if all(end - start <= MOST_LABELS for start, end in ranges)]
        if labelled:
            yield f"{indent}switch ({argument}) {{"
            for ranges, result in labelled:
                numbers = sorted(signed(number) for start, end in ranges for number in range(start, end))
                yield from (f"{indent}case {self.number(argument, number)}:" for number in numbers)
                yield from self.lines(result, indent + "    ", default[1])
            yield f"{indent}}}"
        yield from self.lines(default[1], indent, after)

    def number(self, what: str, number: int) -> str:
        return self.names.get(what, {}).get(number) or str(number)

    def returned(self, value: Value) -> str:
        if isinstance(value, int):
            return self.number("result", signed(value))
        name = argument_name(value.of) if value.is_input else f"&{value.of}"
        plus = signed(value.plus)
        return name if not plus else f"{name} {'-' if plus < 0 else '+'} {hexadecimal(abs(plus))}"


def argument_name(register: str) -> str:
    """`a1` for r1. A member has its name already."""
    return f"a{register[1:]}" if register in ARGUMENTS else register


def signed(number: int) -> int:
    return number - WRAP if number >= HALF else number


def between(argument: str, start: int, end: int) -> str:
    first, last = signed(start), signed(end - 1)
    if first > last:                                        # as an unsigned number it is one stretch
        argument = f"static_cast<unsigned>({argument})"
        return f"{argument} >= {start:#x}" if end == WRAP else f"({start:#x} <= {argument} && {argument} < {end:#x})"
    if last == HALF - 1:
        return f"{argument} >= {first}"
    if first == -HALF:
        return f"{argument} <= {last}"
    return f"({first} <= {argument} && {argument} <= {last})"


def without_brackets(test: str) -> str:
    return test[1:-1] if test.startswith("(") else test


def inputs_of(tree: Tree) -> set[str]:
    if isinstance(tree, Return):
        return {argument_name(tree.value.of)} if isinstance(tree.value, Sum) and tree.value.is_input else set()
    return {argument_name(tree.argument)}.union(*(inputs_of(result) for _, result in tree.cases))


def show_switch(rom: Rom, function: Function, names: dict[str, dict[int, str]]) -> str:
    try:
        tree = follow(rom, function)
    except CannotFollow as reason:
        raise UserError(f"{function.name} does more than turn numbers into another: {reason}.",
                        f"Read it with: kiloflop match show {function.typed}") from None
    inputs = " ".join(inputs_of(tree))
    last = max((number for number in range(4) if re.search(rf"\ba{number}\b", inputs)), default=-1)
    parameters = ", ".join(f"const char *a{number}" if f"(a{number} " in inputs else f"int a{number}"
                           for number in range(last + 1))
    return "\n".join([f"int {function.name}({parameters})", "{", *Writer(names).lines(tree), "}"])
