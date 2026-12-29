"""The program of the DS's second CPU, the ARM7: sound, touch screen, wireless. Every game carries Nintendo's own.

dsd copies this program from the ROM as it is. Here it is rebuilt from NitroSDK's source, and compare.py compares it
with the ROM's. The linker writes it to `build/arm7/arm7.bin`, as the linker script says.

The layout file says what goes where, one line each:

    static NAME ADDRESS             a block of memory; the lines after it say what it holds
    autoload NAME ADDRESS           a block the start-up code copies to its place
      object SOURCE                 everything in a source file
      object SOURCE (.wram) ...     only these sections of it
      function SOURCE NAME          one function of it
      library FILE.a                what the program uses of a library that has no source
      gap START END (.text)         a part of the ROM's program that has no source yet, by its addresses up to, not
                                    including, END, and the section it is in
    keep NAME ...                   functions that only a gap calls. The linker can't see that, and would drop them

The first block is the static one, and there is only one. Two autoloads have to be called MAIN and WRAM, because the
script gives NitroSDK the free memory behind them.

The bytes of a gap have the addresses of other parts in them. They are right as long as everything is in its place, so
a changed program can't have gaps.
"""
from __future__ import annotations

import argparse
import os
import re
import struct
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from kiloflop.errors import UserError, run
from kiloflop.formats.dsd import DsdSymbol, Range, read_symbols
from kiloflop.formats.elf import (
    SHF_ALLOC,
    SHF_EXECUTE,
    SHF_WRITE,
    SHT_NOBITS,
    SHT_PROGBITS,
    Binding,
    Section,
    Symbol,
    SymbolKind,
    write_object,
)
from kiloflop.game import load_for_step
from kiloflop.tools import run_metrowerks, write_object_list

# The sections of a block, in the order NitroSDK's own linker script puts them.
STATIC_SECTIONS = (".text", ".init", ".rodata", ".ctor", ".wram", ".sdata", ".data")
AUTOLOAD_SECTIONS = (".text", ".rodata", ".wram", ".sdata", ".data")
BSS_SECTIONS = (".sbss", ".bss", ".wram.bss")
CODE_SECTIONS = (".text", ".init", ".wram")
GAP_SECTIONS = [f"({name})" for name in (*STATIC_SECTIONS, *BSS_SECTIONS)]

ADDRESS = re.compile("0x[0-9a-fA-F]+")
LARGEST_ALIGNMENT = 32
MACHINE_FLAGS = 0x05000000              # of an object for ARM, in the current version of its format
AUTOLOAD = struct.Struct("<3I")         # address, size and size of the .bss: a row of the table that ends the program


@dataclass
class Item:
    kind: str                           # object, function, library or gap
    path: str                           # of a gap: the name of its object, which write_gaps makes
    names: list[str]                    # the sections of an object, or the function
    area: Range | None = None           # the addresses of a gap

    def lines(self, section: str) -> list[str]:
        """What the linker script says to take from this item for a section."""
        if self.kind == "library":
            return [f"{PurePosixPath(self.path).name} ({section})"]
        if self.kind == "function":
            return [f"OBJECT({self.names[0]}, {object_stem(self.path)}.o)"] if section == ".text" else []
        return [f"{object_stem(self.path)}.o ({section})"] if not self.names or section in self.names else []


@dataclass
class Block:
    name: str
    address: str
    items: list[Item] = field(default_factory=list)

    def section(self, name: str) -> str:
        return "".join(f"    {line}\n" for item in self.items for line in item.lines(name)) + "    . = ALIGN(4);\n"


@dataclass
class Layout:
    static: Block
    autoloads: list[Block]
    keep: list[str]                     # what the linker must not drop, although no object refers to it

    @property
    def items(self) -> list[Item]:
        return [item for block in (self.static, *self.autoloads) for item in block.items]

    def paths(self, *kinds: str) -> list[str]:
        return list(dict.fromkeys(item.path for item in self.items if item.kind in kinds))

    @property
    def sources(self) -> list[str]:
        return self.paths("object", "function")

    @property
    def libraries(self) -> list[str]:
        return self.paths("library")

    @property
    def gaps(self) -> list[str]:
        return self.paths("gap")


def read_layout(path: Path) -> Layout:
    blocks: list[Block] = []
    keep: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        match line.split("#")[0].split():
            case []:
                pass
            case ["static", name, address] if not blocks:
                blocks.append(Block(name, address))
            case ["autoload", name, address] if blocks:
                blocks.append(Block(name, address))
            case ["object", source, *sections] if blocks:
                blocks[-1].items.append(Item("object", source, [section.strip("()") for section in sections]))
            case ["function", source, name] if blocks:
                blocks[-1].items.append(Item("function", source, [name]))
            case ["library", file] if blocks:
                blocks[-1].items.append(Item("library", file, []))
            case ["gap", start, end, section] if (blocks and section in GAP_SECTIONS and ADDRESS.fullmatch(start)
                                                  and ADDRESS.fullmatch(end)):
                area = Range(section.strip("()"), int(start, 16), int(end, 16))
                blocks[-1].items.append(Item("gap", f"gap_{area.start:08x}", [area.section], area))
            case ["keep", *names] if names:
                keep += names
            case _:
                raise UserError(f'{path}: "{line.strip()}" is not a line of a layout file, or not in its place.',
                                "Kiloflop's build/arm7.py describes them.")
    if missing := {"MAIN", "WRAM"} - {block.name for block in blocks[1:]}:
        raise UserError(f"{path} has no autoload called {' and none called '.join(sorted(missing))}.",
                        "Kiloflop's build/arm7.py says what the file needs.")
    return Layout(blocks[0], blocks[1:], keep)


def object_stem(source: str) -> str:
    """The whole path in one name: the linker script tells objects apart by file name alone."""
    return "_".join(PurePosixPath(source).with_suffix("").parts)


def linker_script(layout: Layout, irq_stack: int, system_stack: int) -> str:
    """The linker script of this program. It follows the layout of NitroSDK's own template for this CPU: the order of
    the sections and the names are NitroSDK's, because its start-up code reads them.

    The file starts with the static block, then holds each autoload, then a table of their addresses and sizes. The
    names that start with SDK_ are the ones NitroSDK's code reads.
    """
    static, autoloads = layout.static, layout.autoloads
    memory = [f"  {static.name} (RWX) : ORIGIN = {static.address}, LENGTH = 0 > arm7.bin"]
    memory += [f"  {block.name} (RWX) : ORIGIN = {block.address}, LENGTH = 0 >> arm7.bin" for block in autoloads]
    memory.append("  binary.AUTOLOAD_INFO (RWX) : ORIGIN = 0, LENGTH = 0 >> arm7.bin")

    text = [f"  .{static.name}: {{\n    ALIGNALL(4); . = ALIGN(4);\n    SDK_STATIC_START = .;\n"]
    for section in STATIC_SECTIONS:
        if section == ".ctor":
            text.append("    __sinit__ = .;\n" + static.section(section) + "    WRITEW 0;\n")
        else:
            text.append(static.section(section))
    text.append(f"    SDK_STATIC_END = .;\n  }} > {static.name}\n"
                f"  .{static.name}.bss: {{\n    ALIGNALL(4); . = ALIGN(4);\n    SDK_STATIC_BSS_START = .;\n"
                + "".join(static.section(section) for section in BSS_SECTIONS)
                + f"    SDK_STATIC_BSS_END = .;\n  }} >> {static.name}\n"
                "  SDK_AUTOLOAD_START = SDK_STATIC_END;\n  SDK_AUTOLOAD_SIZE = 0;\n")
    for block in autoloads:
        prefix = f"SDK_AUTOLOAD.{block.name}"
        text.append(f"  .{block.name}: {{\n    ALIGNALL(4); . = ALIGN(4);\n    {prefix}.START = .;\n"
                    + "".join(block.section(section) for section in AUTOLOAD_SECTIONS)
                    + f"    {prefix}.SIZE = . - {prefix}.START;\n"
                    f"    SDK_AUTOLOAD_SIZE = SDK_AUTOLOAD_SIZE + {prefix}.SIZE;\n  }} > {block.name}\n"
                    f"  .{block.name}.bss: {{\n    ALIGNALL(4); . = ALIGN(4);\n    {prefix}.BSS_START = .;\n"
                    + "".join(block.section(section) for section in BSS_SECTIONS)
                    + f"    {prefix}.BSS_END = .;\n    {prefix}.BSS_SIZE = . - {prefix}.BSS_START;\n"
                    f"  }} >> {block.name}\n")
    text.append("  .binary.AUTOLOAD_INFO: {\n"
                + "".join(f"    WRITEW ADDR(.{block.name});\n    WRITEW SDK_AUTOLOAD.{block.name}.SIZE;\n"
                          f"    WRITEW SDK_AUTOLOAD.{block.name}.BSS_SIZE;\n" for block in autoloads)
                + "  } > binary.AUTOLOAD_INFO\n"
                "  SDK_AUTOLOAD_LIST = SDK_AUTOLOAD_START + SDK_AUTOLOAD_SIZE;\n"
                "  SDK_AUTOLOAD_LIST_END = SDK_AUTOLOAD_LIST + SIZEOF(.binary.AUTOLOAD_INFO);\n"
                "  SDK_WRAM_ARENA_LO = SDK_AUTOLOAD.WRAM.BSS_END;\n"
                "  SDK_SUBPRIV_ARENA_LO = SDK_AUTOLOAD.MAIN.BSS_END;\n"
                f"  SDK_IRQ_STACKSIZE = {irq_stack};\n  SDK_SYS_STACKSIZE = {system_stack};\n")
    kept = [*layout.keep, *layout.gaps]
    active = f"FORCE_ACTIVE {{ {', '.join(kept)} }}\n\n" if kept else ""
    return "MEMORY {\n" + "\n".join(memory) + f"\n}}\n\n{active}SECTIONS {{\n" + "".join(text) + "}\n"


def original_blocks(layout: Layout, original: bytes) -> Iterator[tuple[Block, bytes]]:
    """What the original program has in each block. Its .bss counts as zeros."""
    table_at = len(original) - AUTOLOAD.size * len(layout.autoloads)
    table = list(AUTOLOAD.iter_unpack(original[table_at:]))
    at = table_at - sum(size for _, size, _ in table)
    yield layout.static, original[:at]
    for block, (_, size, bss_size) in zip(layout.autoloads, table, strict=True):
        yield block, original[at:at + size] + bytes(bss_size)
        at += size


def write_gaps(layout: Layout, original: bytes, symbols: list[DsdSymbol], folder: Path) -> None:
    """Write an object for each gap: its part of the original, with the names that `symbols` has there."""
    for block, contents in original_blocks(layout, original):
        address = int(block.address, 16)
        for item in block.items:
            if area := item.area:
                part = contents[max(area.start - address, 0):max(area.end - address, 0)]
                if not part or len(part) != area.end - area.start:
                    raise UserError(f"The gap from 0x{area.start:08x} to 0x{area.end:08x} is not inside "
                                    f"{block.name}, which goes from 0x{address:08x} to "
                                    f"0x{address + len(contents):08x}.", "Correct it in the layout file.")
                write_gap(folder / f"{item.path}.o", area, part, symbols)


def write_gap(path: Path, area: Range, contents: bytes, symbols: list[DsdSymbol]) -> None:
    is_bss = area.section in BSS_SECTIONS
    section = Section(area.section, SHT_NOBITS if is_bss else SHT_PROGBITS,
                      SHF_ALLOC | (SHF_EXECUTE if area.section in CODE_SECTIONS else SHF_WRITE), len(contents),
                      min(area.start & -area.start, LARGEST_ALIGNMENT), b"" if is_bss else contents)
    found = [Symbol(path.stem, section)]                # for the linker script, which says that this one stays
    for symbol in symbols:
        if area.start <= symbol.address < area.end:
            offset = symbol.address - area.start
            if symbol.is_function:
                found.append(Symbol("$t" if symbol.is_thumb else "$a", section, offset, binding=Binding.LOCAL))
            found.append(Symbol(symbol.name, section, offset, symbol.size or 0,
                                SymbolKind.FUNCTION if symbol.is_function else SymbolKind.OBJECT,
                                Binding.LOCAL if symbol.scope == "local" else Binding.GLOBAL))
    write_object(path, [section], found, MACHINE_FLAGS)


def size_of_gaps(layout: Layout) -> int:
    """How many bytes of the program have no source yet. Nothing is in a .bss, so that doesn't count."""
    return sum(item.area.end - item.area.start for item in layout.items
               if item.area and item.area.section not in BSS_SECTIONS)


def main() -> None:
    game, _ = load_for_step(argparse.ArgumentParser(description="Link the ARM7 program."))
    assert game.arm7, "the graph has this step only when the config has an [arm7] table"
    folder = game.build / "arm7"
    layout = read_layout(game.arm7.layout)
    if layout.gaps:
        symbols = read_symbols(game.arm7.symbols) if game.arm7.symbols else []
        write_gaps(layout, game.original_arm7.read_bytes(), symbols, folder)
    script = linker_script(layout, game.arm7.irq_stack_size, game.arm7.system_stack_size)
    (folder / "arm7.lcf").write_text(script, encoding="utf-8", newline="\n")
    objects = [f"{object_stem(source)}.o" for source in (*layout.sources, *layout.gaps)]
    objects += [Path(os.path.relpath(game.root / library, folder)).as_posix() for library in layout.libraries]
    write_object_list(folder / "objects.txt", objects)
    run_metrowerks(game.toolchain / "mwccarm" / game.arm7.linker / "mwldarm.exe",
                   [*game.arm7.link_flags, "@objects.txt", "arm7.lcf", "-o", "arm7.elf"], folder)


if __name__ == "__main__":
    run(main)
