"""`kiloflop match show FUNCTION`: a function of the ROM, short enough to read in one go.

A paragraph is a piece of code that is only entered at its start, after a label with its distance from the function's
start. Several instructions share a line, and a line ends with each call. What `ldr` takes from behind the code stands
where it is read, by its name or as the text that is there. `r0 = s8 r1` is a pair of shifts, the way the compiler cuts
a number to a smaller type.
"""
from __future__ import annotations

from collections.abc import Iterator

from kiloflop.matching.code import Constant, Instruction, instructions
from kiloflop.matching.rom import Address, Function, Rom, hexadecimal

WIDTH = 112
SHOWN_USERS = 8
SHOWN_TEXT = 60                         # characters of a text


def show_function(rom: Rom, function: Function) -> str:
    return f"{heading(rom, function)}\n\n{listing(rom, function)}"


def heading(rom: Rom, function: Function) -> str:
    code = "Thumb, " if function.is_thumb else ""
    lines = [f"{function.name}   {function.module}:0x{function.address:08x}, {code}{function.size} bytes, "
             f"{function.where}"]
    users = [rom.functions[place] for place in sorted(rom.users[function.place]) if place in rom.functions]
    tables = [place for place in rom.users[function.place] if place not in rom.functions]
    called = [f"{user.name} ({user.where})" for user in users if user is not function][:SHOWN_USERS]
    if len(users) > SHOWN_USERS:
        called.append(f"and {len(users) - SHOWN_USERS} more")
    lines += [f"  used by   {name}" for name in called]
    lines += [f"  in        {rom.name(place)}" for place in sorted(tables)[:SHOWN_USERS]]
    return "\n".join(lines)


def listing(rom: Rom, function: Function) -> str:
    code = instructions(rom, function)
    labels = {step.goes_to for step in code if step.goes_to is not None and not step.is_call}
    labels |= {case for step in code for case in step.cases}
    lines, line = [], ""
    for at, text, ends_line in written_out(rom, function, code):
        if at in labels:
            lines += [line] if line.strip() else []
            lines.append("")
            line = f"{at - function.address:5x}:"
        if len(line) + len(text) > WIDTH:
            lines.append(line)
            line = ""
        line = f"{line or ' ' * 6} {text};"
        if ends_line:
            lines.append(line)
            line = ""
    return "\n".join([*lines, line]).strip("\n").rstrip()


def written_out(rom: Rom, function: Function, code: tuple[Instruction, ...]) -> Iterator[tuple[int, str, bool]]:
    """Each instruction's address, what to show for it, and whether the line ends there."""
    targets = {step.goes_to for step in code}.union(*(step.cases for step in code))
    skip = False
    for step, following in zip(code, [*code[1:], None], strict=True):
        if skip:
            skip = False
        elif following and following.address not in targets and (cut := cut_to_type(step, following)):
            yield step.address, cut, False
            skip = True
        else:
            yield step.address, instruction_text(rom, function, step), step.is_call


def instruction_text(rom: Rom, function: Function, step: Instruction) -> str:
    name = step.text.split(" ")[0]
    if step.goes_to is not None:
        if (target := rom.references.get((function.module, step.address))) and target != function.place:
            return f"{name} {rom.name(target)}"
        if function.address <= step.goes_to < function.end:
            return f"{name} {step.goes_to - function.address:x}"
        return f"{name} 0x{step.goes_to:08x}"
    if step.cases:
        return f"{step.text} to {', '.join(f'{case - function.address:x}' for case in step.cases)}"
    if step.operands and isinstance(step.operands[-1], Constant):
        return f"{name} {step.operands[0]}, ={constant_text(rom, (function.module, step.operands[-1].address))}"
    return step.text.replace("#", "")


def constant_text(rom: Rom, place: Address) -> str:
    target = rom.references.get(place)
    if target is None:
        return hexadecimal(rom.word(place))
    if rom.is_text(target):
        text = "".join(chr(byte) if 0x20 <= byte < 0x7F else "." for byte in rom.text(target))
        text = f'"{text[:SHOWN_TEXT]}{"..." if len(text) > SHOWN_TEXT else ""}"'
        is_sure = len(rom.text(target)) > 3 and rom.text(target).isascii()
        return text if is_sure else f"{rom.name(target)} {text}"        # it can be a number, or a table of bytes
    return rom.name(target)


def cut_to_type(first: Instruction, second: Instruction) -> str | None:
    """`lsl r0, r1, #24` and `asr r0, r0, #24` cut a number to an s8. With `lsr` it is a u8."""
    if first.name != "lsl" or second.name not in ("asr", "lsr") or first.condition != second.condition:
        return None
    match first.operands, second.operands:
        case (str(held), str(value), int(up)), (str(result), str(source), int(down)) if (
                up == down and up in (16, 24) and source == held):
            sign = "s" if second.name == "asr" else "u"
            condition = f" if {first.condition}" if first.condition else ""
            return f"{result} = {sign}{32 - up} {value}{condition}"
    return None
