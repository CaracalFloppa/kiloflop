"""The program of the DS's second CPU, the ARM7: sound, touch screen, wireless. Every game carries Nintendo's own.

dsd copies this program from the ROM as it is. Here it is rebuilt from NitroSDK's source, and must come out the same.
The layout file says what goes where, one line each:

    static NAME ADDRESS             a block of memory; the lines after it say what it holds
    autoload NAME ADDRESS           a block the start-up code copies to its place
      object SOURCE                 everything in a source file
      object SOURCE (.wram) ...     only these sections of it
      function SOURCE NAME          one function of it
      library FILE.a                what the program uses of a library that has no source
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from kiloflop.errors import UserError, run
from kiloflop.game import Game
from kiloflop.tools import run_metrowerks

# The sections of a block, in the order NitroSDK's own linker script puts them.
STATIC_SECTIONS = (".text", ".init", ".rodata", ".ctor", ".wram", ".sdata", ".data")
AUTOLOAD_SECTIONS = (".text", ".rodata", ".wram", ".sdata", ".data")
BSS_SECTIONS = (".sbss", ".bss", ".wram.bss")


@dataclass
class Item:
    kind: str                           # object, function or library
    path: str
    names: list[str]                    # the sections of an object, or the function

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

    def paths(self, *kinds: str) -> list[str]:
        items = [item for block in (self.static, *self.autoloads) for item in block.items]
        return list(dict.fromkeys(item.path for item in items if item.kind in kinds))

    @property
    def sources(self) -> list[str]:
        return self.paths("object", "function")

    @property
    def libraries(self) -> list[str]:
        return self.paths("library")


def read_layout(path: Path) -> Layout:
    blocks: list[Block] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        match line.split("#")[0].split():
            case []:
                pass
            case ["static" | "autoload", name, address]:
                blocks.append(Block(name, address))
            case ["object" | "function" | "library" as kind, path_of_item, *names] if blocks:
                blocks[-1].items.append(Item(kind, path_of_item, [name.strip("()") for name in names]))
            case _:
                raise UserError(f'{path}: "{line.strip()}" is not a line of a layout file.',
                                "Kiloflop's build/arm7.py describes them.")
    return Layout(blocks[0], blocks[1:])


def object_stem(source: str) -> str:
    """A name for the object that no other source has: the linker script tells objects apart by file name alone."""
    parts = PurePosixPath(source).with_suffix("").parts
    return "_".join(part for part in parts[2:] if part not in ("libraries", "components", "src", "asm"))


def linker_script(layout: Layout, irq_stack: int, system_stack: int) -> str:
    """NitroSDK's linker script for this CPU, with the layout filled in.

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
    return "MEMORY {\n" + "\n".join(memory) + "\n}\n\nSECTIONS {\n" + "".join(text) + "}\n"


def main() -> None:
    argparse.ArgumentParser(description="Link the ARM7 program and compare it with the ROM's.").parse_args()
    game = Game.load(Path.cwd())
    assert game.arm7, "the graph has this step only when the config has an [arm7] table"
    folder = game.build / "arm7"
    layout = read_layout(game.arm7.layout)
    script = linker_script(layout, game.arm7.irq_stack_size, game.arm7.system_stack_size)
    (folder / "arm7.lcf").write_text(script, encoding="utf-8", newline="\n")
    objects = [f"{object_stem(source)}.o" for source in layout.sources]
    objects += [f"../../{library}" for library in layout.libraries]
    (folder / "objects.txt").write_text("\n".join(objects) + "\n", encoding="utf-8", newline="\n")
    run_metrowerks(game.toolchain / "mwccarm" / game.arm7.linker / "mwldarm.exe",
                   [*game.arm7.link_flags, "@objects.txt", "arm7.lcf", "-o", "arm7.elf"], folder)

    built, original = ((path / "arm7.bin").read_bytes() for path in (folder, game.extracted_rom / "arm7"))
    if built != original:
        first = next((index for index, pair in enumerate(zip(built, original, strict=False)) if pair[0] != pair[1]),
                     min(len(built), len(original)))
        raise UserError(f"The ARM7 program differs from the ROM's: {len(built)} bytes, not {len(original)}, and the "
                        f"first difference is at offset 0x{first:x}.",
                        "Its source is Nintendo's, so check the [arm7] flags in kiloflop.toml and "
                        f"{game.arm7.layout.relative_to(game.root)}.")


if __name__ == "__main__":
    run(main)
