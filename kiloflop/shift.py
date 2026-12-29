"""`kiloflop shift`: build a ROM in which everything lies elsewhere, to see that nothing counts on the old addresses.

Whoever changes a game moves what comes after the change. This moves all of it at once, and changes nothing else. The
linker leaves room in front of the first piece of each kind of code and data, in every module, and a little more in
front of every eighth piece of data that follows. A piece is what one source gives to a module. So variables that are
far from each other don't keep their distance either, and those of the .bss move like all else.

All moves by whole lines of the CPU's cache, 32 bytes. Then the code takes as long as before, and NitroSDK reads files
the same way, which depends on where in a line they go. What still takes longer is loading: an overlay's file has the
added room in it, and so has the main program's, which the console reads again after a reset. So there is a copy of the
original with zeros behind them. These two ROMs can be compared frame by frame.

What stays is what a DS wants in its place: the first bytes of the main program, up to the end of the source that it
starts in, and where each of the fast memories begins.

    build/shift/link/               the link, as in build/link/
    build/shift/<game>-shifted.nds
    build/shift/<game>-original.nds  the original, for comparison: loading takes as long as in the shifted game

The `addresses` check says which numbers in the code would now be wrong: checks/addresses.py. What it can't see shows
when the game is played, so this command writes the ROM in any case. Played with the same buttons at the same moments,
it has to show the same pictures as the original.
"""
from __future__ import annotations

import re
import struct
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from kiloflop.build.link import link
from kiloflop.build.place import linked_files, write_link_config
from kiloflop.build.rom import HEADER_CHECKSUM, crc16, write_rom, write_rom_config
from kiloflop.checks import Skipped
from kiloflop.checks.addresses import find, line_about
from kiloflop.checks.tree import Tree
from kiloflop.errors import UserError
from kiloflop.formats.dsd import Module
from kiloflop.formats.elf import ObjectFile, SymbolKind
from kiloflop.game import Game

# Bytes in front of the first piece of a kind, and of every eighth further one. Overlays only get the small ones, for
# they come after the main program and move with it. So does a fast memory with less than `ENOUGH` bytes left.
FIRST, FURTHER, EVERY, ENOUGH = 256, 32, 8, 2048
CODE, DATA = (".text", ".init"), (".rodata", ".data", ".bss")       # not .ctor, a list that has to stay in one piece
FAST_MEMORIES = {"ITCM": 0x8000, "DTCM": 0x4000}                    # and their sizes
START_OF_FREE_MEMORY = "SDK_MAIN_ARENA_LO"                          # as NitroSDK calls it: see build/script.py


@dataclass(frozen=True)
class Moved:
    """A function or variable, by its place in the game and in the shifted one."""
    name: str
    before: int
    after: int


def shift(game: Game) -> None:
    if not (game.build / "link" / "game.elf").is_file():
        raise UserError(f"{game.root} is not built yet.", f"Run `{f'ninja {game.version}'.strip()}` there first.")
    try:
        wrong, unsure, _ = find(Tree(game))
    except Skipped as reason:
        raise UserError(f"This {reason}.") from None
    built, folder = game.build / "link", game.build / "shift" / "link"
    folder.mkdir(parents=True, exist_ok=True)
    write_link_config(game, linked_files(game.modules), folder / "config")
    objects = [built / path for path in (built / "objects.txt").read_text(encoding="utf-8").splitlines()]
    (folder / "objects.txt").write_text("".join(f"{path.as_posix()}\n" for path in objects), encoding="utf-8",
                                        newline="\n")
    script = (built / "arm9.lcf").read_text(encoding="utf-8")
    before = ObjectFile.read(built / "game.elf")
    script = leave_room(script, start_object(game, script, objects), full_memories(marks_of(before)))
    (folder / "arm9.lcf").write_text(script, encoding="utf-8", newline="\n")
    link(game, folder)

    after = ObjectFile.read(folder / "game.elf")
    for line in describe(game, before, after):
        print(line)
    write_rom_config(game, folder, game.build / "arm7" / "arm7.bin")
    rom = game.build / "shift" / f"{game.name}-shifted.nds"
    write_rom(game, folder, rom)
    copy = game.build / "shift" / f"{game.name}-original.nds"
    copy.write_bytes(with_longer_files(game.read_rom(), rom.read_bytes(), marks_of(before)[START_OF_FREE_MEMORY]))
    print(f"{rom.relative_to(game.root).as_posix()}\n{copy.relative_to(game.root).as_posix()}, to compare it with")
    if unsure:
        print("\nThese may be addresses, and then they are wrong now. Most such numbers are something else:")
        for each in unsure:
            print(f"  {line_about(each)}")
    if wrong:
        raise UserError("These still lead to where something was:\n"
                        + "\n".join(f"  {line_about(each)}" for each in wrong),
                        "Correct them: the ROM is there, but it can't work. `ninja check` finds them as well.")
    print("\nNo address was found that is written as a number. Now play both ROMs: Kiloflop's docs/mods.md says how to "
          "compare them.")


# ---------------------------------------------------------------------------------------------------- the linker script

def start_object(game: Game, script: str, objects: list[Path]) -> str:
    """The object that the program starts in: a source's, or a part cut from the ROM."""
    paths = {path.name: path for path in objects}
    for name in re.findall(r"^ +(\S+\.o)\(\.text\)$", script, re.M):
        symbols = ObjectFile.read(paths[name]).symbols
        if any(symbol.name == game.start_function and symbol.section for symbol in symbols):
            return name
    raise UserError(f"No object has the function that the program starts with, {game.start_function}.",
                    "Run `ninja` again.")


def full_memories(marks: dict[str, int]) -> tuple[str, ...]:
    found = []
    for name, size in FAST_MEMORIES.items():
        if f"{name}_TEXT_START" in marks:
            start, end = extent(name, marks)
            if size - (end - start) < ENOUGH:
                found.append(name)
    return tuple(found)


def leave_room(script: str, start: str, full: tuple[str, ...] = ()) -> str:
    """The linker script, with room in front of the pieces. In the main program, that begins after the code of the
    object `start` and what Nintendo's start-up code has right behind it."""
    lines, part, count, reached = [], "", 0, False
    for line in script.splitlines():
        if mark := re.match(r" +(\w+?_[\w.]+)_START = \.;$", line):
            part, count = mark[1], 0
        if piece := re.match(r" +(\S+\.o)\((\.\w+)[\w.]*\)$", line):
            reached = reached or piece[1] == start
            stays = piece[1] == start or not reached
            if piece[2] in (*CODE, *DATA) and not (part == "ARM9_TEXT" and stays):
                if not count or piece[2] in DATA and count % EVERY == 0:
                    is_small = count or part.startswith(("OV", *full))
                    lines.append(f"        . = . + {FURTHER if is_small else FIRST};")
                count += 1
        lines.append(line)
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------------------ what came of it

def describe(game: Game, before: ObjectFile, after: ObjectFile) -> list[str]:
    old, new = marks_of(before), marks_of(after)
    check_room(game.modules, old, new)
    lines = []
    for module in game.modules:
        moved = moved_in(module, before, after)
        distances = [each.after - each.before for each in moved if each.after != each.before]
        if distances:
            stay = f", {len(moved) - len(distances):,} stay in their place" if len(distances) < len(moved) else ""
            lines.append(f"{module.name:<6}{len(distances):>7,} functions and variables moved, by {min(distances):,} "
                         f"to {max(distances):,} bytes{stay}")
        elif moved:
            raise UserError(f"Nothing in {module.name} moved.",
                            "This is a fault in Kiloflop's linker script. Please report it.")
        else:
            lines.append(f"{module.name:<6}      0 functions and variables: it has none")
    taken = new[START_OF_FREE_MEMORY] - old[START_OF_FREE_MEMORY]
    return [*lines, f"The game has {taken:,} bytes less memory to work with"
            + (f", of {game.memory_for_mods:,} that it can spare" if game.memory_for_mods is not None else "")]


def moved_in(module: Module, before: ObjectFile, after: ObjectFile) -> list[Moved]:
    """Private names can occur twice in a module. Both links have the same things in the same order."""
    def places(program: ObjectFile) -> dict[str, list[int]]:
        found = defaultdict(list)
        for symbol in program.symbols:
            if (symbol.section and symbol.section.name == section_of(module) and symbol.is_named
                    and symbol.kind in (SymbolKind.FUNCTION, SymbolKind.OBJECT)):
                found[symbol.name].append(symbol.offset)
        return found

    old, new = places(before), places(after)
    return [Moved(name, *pair) for name in old
            for pair in zip(sorted(old[name]), sorted(new[name]), strict=True)]


def section_of(module: Module) -> str:
    """What the linker script calls a module."""
    return "ARM9" if module.name == "main" else module.name.upper()


def marks_of(program: ObjectFile) -> dict[str, int]:
    """The names that the linker script gives to places."""
    return {symbol.name: symbol.offset for symbol in program.symbols if symbol.name}


def check_room(modules: list[Module], before: dict[str, int], after: dict[str, int]) -> None:
    """Whether nothing lies in the place of something else now, and all is still in its memory."""
    names = [section_of(module) for module in modules]
    old, new = ({name: extent(name, marks) for name in names} for marks in (before, after))
    for index, first in enumerate(names):
        for second in names[index + 1:]:
            if overlap(new[first], new[second]) and not overlap(old[first], old[second]):
                raise UserError(f"In the shifted game, {first} and {second} lie in the same place, and in the original "
                                "they don't.", "This is a fault in Kiloflop's linker script. Please report it.")
    for name, size in FAST_MEMORIES.items():
        if name in new and new[name][1] - new[name][0] > size:
            raise UserError(f"The shifted {name} has {new[name][1] - new[name][0] - size:,} bytes too much for that "
                            "fast memory.", "The original has too little room left in it to move what is there.")


def extent(name: str, marks: dict[str, int]) -> tuple[int, int]:
    places = [address for mark, address in marks.items() if re.fullmatch(rf"{name}_[\w.]+_(START|END)", mark)]
    return min(places), max(places)


def overlap(first: tuple[int, int], second: tuple[int, int]) -> bool:
    return max(first[0], second[0]) < min(first[1], second[1])


# ---------------------------------------------------------------------------------------------- the original to compare

@dataclass(frozen=True)
class OverlayEntry:
    """What the header of a ROM leads to, for each overlay."""
    address: int
    size: int                           # of what is loaded
    bss_size: int
    file: int
    is_compressed: bool

    @property
    def end(self) -> int:
        return self.address + self.size + self.bss_size


class Rom:
    """The program's part of a ROM. The header has the places of the program and of the tables: overlays and files."""
    PROGRAM, PROGRAM_SIZE, FILES, OVERLAYS, OVERLAYS_SIZE, END = 0x20, 0x2C, 0x48, 0x50, 0x54, 0x80
    ENTRY = 32                          # bytes for each overlay in its table

    def __init__(self, contents: bytes):
        self.contents = bytearray(contents)

    def number(self, place: int) -> int:
        return struct.unpack_from("<I", self.contents, place)[0]

    def write(self, place: int, *numbers: int) -> None:
        struct.pack_into(f"<{len(numbers)}I", self.contents, place, *numbers)

    def overlays(self) -> list[OverlayEntry]:
        table = self.number(self.OVERLAYS)
        found = []
        for place in range(table, table + self.number(self.OVERLAYS_SIZE), self.ENTRY):
            _, address, size, bss_size, _, _, file, flags = struct.unpack_from("<8I", self.contents, place)
            found.append(OverlayEntry(address, size, bss_size, file, bool(flags >> 24 & 1)))
        return found

    def file(self, number: int) -> bytes:
        start, end = struct.unpack_from("<2I", self.contents, self.number(self.FILES) + number * 8)
        return bytes(self.contents[start:end])

    def add(self, contents: bytes) -> int:
        """Put this behind everything else, and return where it is."""
        place = (self.number(self.END) + 511) // 512 * 512
        end = place + len(contents)
        self.contents.extend(b"\xff" * (end - len(self.contents)))
        self.contents[place:end] = contents
        self.write(self.END, end)
        return place


def with_longer_files(original: bytes, shifted: bytes, free_memory: int) -> bytes:
    """The original with zeros behind the main program and each overlay, so that their files are as long as the shifted
    game's. The zeros go where the .bss is, which is cleared anyway, and behind an overlay on into memory that nothing
    uses, if there is any."""
    rom, other = Rom(original), Rom(shifted)
    overlays = rom.overlays()
    table = bytearray(rom.contents[rom.number(Rom.OVERLAYS):][:rom.number(Rom.OVERLAYS_SIZE)])
    for index, (entry, longer) in enumerate(zip(overlays, other.overlays(), strict=True)):
        limit = min([free_memory, *(each.address for each in overlays if each.address >= entry.end)])
        size = max(entry.size, min(longer.size, limit - entry.address))
        contents = rom.file(entry.file)
        if not entry.is_compressed:
            contents = contents[:entry.size].ljust(size, b"\0")
            struct.pack_into("<2I", table, index * Rom.ENTRY + 8, size, max(entry.bss_size - size + entry.size, 0))
        place = rom.add(contents)
        rom.write(rom.number(Rom.FILES) + entry.file * 8, place, place + len(contents))
    rom.write(Rom.OVERLAYS, rom.add(bytes(table)))

    # The overlays' table and files were behind the program, so there is room now.
    end = rom.number(Rom.PROGRAM) + rom.number(Rom.PROGRAM_SIZE)
    new_end = other.number(Rom.PROGRAM) + other.number(Rom.PROGRAM_SIZE)
    if end < new_end <= room_for_program(rom, end):
        rom.contents[end:new_end] = bytes(new_end - end)
        rom.write(Rom.PROGRAM_SIZE, new_end - rom.number(Rom.PROGRAM))
    rom.contents[HEADER_CHECKSUM] = crc16(rom.contents[:HEADER_CHECKSUM.start]).to_bytes(2, "little")
    return bytes(rom.contents)


def room_for_program(rom: Rom, end: int) -> int:
    """Where the next thing in the ROM begins: the second CPU's program, a table, or a file."""
    first, size = rom.number(Rom.FILES), rom.number(Rom.FILES + 4)
    starts = [rom.number(place) for place in (0x30, 0x40, Rom.FILES, Rom.OVERLAYS, 0x68)]
    starts += [rom.number(place) for place in range(first, first + size, 8)]
    return min(start for start in starts if start >= end)
