"""Step 5 of the build: join all objects into the game's modules.

dsd writes the linker script from the game's config. This step adds what the config cannot say, then runs the
original linker, which writes each module to `build/link/build/` and the whole program to `build/link/game.elf`.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path, PurePosixPath

from kiloflop.build.place import linked_files
from kiloflop.errors import UserError, run
from kiloflop.formats.dsd import read_delinks, read_symbols
from kiloflop.game import Game
from kiloflop.tools import dsd_path, run_dsd, run_metrowerks

# What NitroSDK's own linker script defines and its code reads. ARM9 is the main program, ITCM and DTCM are the CPU's
# fast memories, which the start-up code fills, and an arena is the free memory after a module.
SDK_MEMORY = """\
    arena.MAIN : ORIGIN = AFTER({modules})
    arena.MAIN_EX : ORIGIN = 0x023e0000
    arena.ITCM : ORIGIN = AFTER(ITCM)
    arena.DTCM : ORIGIN = AFTER(DTCM)
"""
SDK_LABELS = {"ARM9_DATA_END": "SDK_OVERLAY_DIGEST", "DTCM_DATA_START": "SDK_AUTOLOAD_DTCM_START"}
SDK_SYMBOLS = """
    .arena.MAIN : {{ . = ALIGN(32); SDK_SECTION_ARENA_START = .; }} > arena.MAIN
    .arena.MAIN_EX : {{ . = ALIGN(32); SDK_SECTION_ARENA_EX_START = .; }} > arena.MAIN_EX
    .arena.ITCM : {{ . = ALIGN(32); SDK_SECTION_ARENA_ITCM_START = .; }} > arena.ITCM
    .arena.DTCM : {{ . = ALIGN(32); SDK_SECTION_ARENA_DTCM_START = .; }} > arena.DTCM
    SDK_MAIN_ARENA_LO = SDK_SECTION_ARENA_START;
    SDK_IRQ_STACKSIZE = {irq_stack_size};
    SDK_SYS_STACKSIZE = {system_stack_size};
    SDK_STATIC_BSS_START = ARM9_BSS_START;
    SDK_STATIC_BSS_END = ARM9_BSS_END;
    SDK_AUTOLOAD_START = ARM9_BSS_START;
    SDK_AUTOLOAD_LIST = SDK_AUTOLOAD_START + (ITCM_BSS_START - ITCM_TEXT_START) + (DTCM_BSS_START - DTCM_DATA_START);
    SDK_AUTOLOAD_LIST_END = SDK_AUTOLOAD_LIST + 2 * 12;
    __sinit__ = ARM9_CTOR_START;
"""
# Second names: the last two are what dsd looks for when it packs the ROM. A game that has the start-up code from
# source knows these places by NitroSDK's names, and until then by dsd's.
SDK_ALIASES = {"SDK_OVERLAY_DIGEST_END": "SDK_OVERLAY_DIGEST", "BuildInfo": "_start_ModuleParams",
               "AutoloadCallback": "_start_AutoloadDoneCallback"}


def complete_script(script: str, game: Game) -> str:
    """Add to dsd's linker script what NitroSDK's own has."""
    script = make_room_to_grow(script, game)
    script = place_startup_sections(script, game)
    for place, name in SDK_LABELS.items():
        script = script.replace(f"{place} = .;\n", f"{place} = .;\n        {name} = .;\n", 1)
    modules = re.findall(r"^ +(ARM9|OV\d+) : ORIGIN", script, re.M)
    script = script.replace("\n}", "\n" + SDK_MEMORY.format(modules=", ".join(modules)) + "}", 1)
    symbols = SDK_SYMBOLS.format(irq_stack_size=game.irq_stack_size, system_stack_size=game.system_stack_size)
    names = {symbol.name for module in game.modules for symbol in read_symbols(module.symbols)}
    symbols += "".join(f"    {alias} = {name};\n" for alias, name in SDK_ALIASES.items() if name in names)
    end = script.rindex("}")
    return script[:end] + symbols + script[end:]


def make_room_to_grow(script: str, game: Game) -> str:
    """Let a changed game be larger than the original.

    - dsd starts the first overlays at a fixed address, the one where the main program ends. They must move with it.
    - Every .bss ends on a cache line, so the module after it starts on one.
    - A file with new kinds of data has them in sections such as `.data.new.ov002` (see fit.py).
    """
    main = next(module for module in game.modules if module.name == "main")
    main_end = (max(area.end for area in read_delinks(main.delinks)[0]) + 31) // 32 * 32
    script = script.replace(f"ORIGIN = 0x{main_end:08x}", "ORIGIN = AFTER(ARM9)")

    def new_sections(line: re.Match) -> str:
        indent, module, kind = line[1], line[2], line[3].lower()
        name = "main" if module == "ARM9" else module.lower()
        return f"{indent}*(.{kind}.new.{name})\n{line[0]}"

    script = re.sub(r"^( +)(\w+?)_(RODATA|DATA|BSS)_END = \.;$", new_sections, script, flags=re.M)
    return re.sub(r"^( +)(\w+_BSS_END = \.;)$", r"\1. = ALIGN(32);\n\1\2", script, flags=re.M)


def place_startup_sections(script: str, game: Game) -> str:
    """Put the sections `[[link.startup]]` lists after the code of the first file in that list."""
    if not game.startup:
        return script
    objects = {file.entry.source: PurePosixPath(file.object_path).name for file in linked_files(game.modules)}
    lines = []
    for row in game.startup:
        if row.label:
            lines.append(f"        . = ALIGN(4);\n        {row.label} = .;\n")
        lines.append(f"        {objects[row.source]}({row.section})\n")
    before, line, after = script.partition(f"{objects[game.startup[0].source]}(.text)\n")
    return before + line + "".join(lines) + after


def explain(output: str) -> str:
    """The linker's errors, with what to do about the most common one."""
    output = "\n".join(line for line in output.splitlines() if ": warning:" not in line)
    missing = sorted(set(re.findall(r"Undefined : \"(.+?)\"", output)))
    if missing:
        output += ("\n\nNo file defines " + ", ".join(missing) + ".\nIf you renamed one, use the same name in the "
                   "source and in symbols.txt.")
    return output


def main() -> None:
    argparse.ArgumentParser(description="Link the game.").parse_args()
    game = Game.load(Path.cwd())
    folder = game.build / "link"
    run_dsd(dsd_path(game.toolchain), "lcf", "--config-path", folder / "config" / "config.yaml")
    script = folder / "arm9.lcf"
    script.write_text(complete_script(script.read_text(encoding="utf-8"), game), encoding="utf-8", newline="\n")

    # When several files define the same inline function, the linker keeps the first. The original's is in the part
    # cut from the ROM, so that part comes first.
    objects = [line.strip('"') for line in (folder / "objects.txt").read_text(encoding="utf-8").splitlines() if line]
    objects = [Path(path).relative_to(folder).as_posix() for path in objects]
    objects.sort(key=lambda path: "/_dsd_gap@" not in path)
    (folder / "objects.txt").write_text("\n".join(objects) + "\n", encoding="utf-8", newline="\n")

    try:
        run_metrowerks(game.toolchain / "mwccarm" / game.linker / "mwldarm.exe",
                       [*game.link_flags, "@objects.txt", "arm9.lcf", "-o", "game.elf"], folder)
    except UserError as failure:
        raise UserError(explain(str(failure))) from None


if __name__ == "__main__":
    run(main)
