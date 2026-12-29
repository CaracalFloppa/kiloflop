"""Change the program of the DS's second CPU. It is replaced in the same way as the game's code, from the objects that
build/arm7.py links."""
from __future__ import annotations

import os
from pathlib import Path

from kiloflop.build.arm7 import Item, linker_script, object_stem, read_layout
from kiloflop.build.compile import compile_source
from kiloflop.errors import UserError
from kiloflop.formats.elf import ObjectFile, write_object
from kiloflop.game import Game, settings_for
from kiloflop.mods.declarations import read_declarations
from kiloflop.mods.description import Mod
from kiloflop.mods.objects import GameObject, defined_in, rename_definition
from kiloflop.tools import run_metrowerks, write_object_list


def build_arm7(game: Game, mods: list[Mod], folder: Path) -> Path:
    """Link the program with the mods' sources for it. Returns the binary."""
    if not game.arm7:
        raise UserError("This game doesn't build the program of the second CPU, so a mod can't change it.",
                        "Leave out the sources in arm7/.")
    folder.mkdir(parents=True, exist_ok=True)
    layout = read_layout(game.arm7.layout)
    if layout.gaps:
        raise UserError("A part of the second CPU's program has no source yet, so a mod can't change it: the addresses "
                        "in that part would be wrong.", "Leave out the sources in arm7/.")
    replaced = read_declarations([source for mod in mods for source in mod.second_cpu]).replaced
    objects, found = [], set()
    for path in layout.sources:
        name = f"{object_stem(path)}.o"
        original = GameObject(name, ObjectFile.read(game.build / "arm7" / name), path, "arm7")
        for symbol in list(defined_in(original.contents)):
            if symbol.name in replaced:
                found.add(symbol.name)
                rename_definition(original, symbol)
        if original.changed:
            write_object(folder / name, original.contents.sections, original.contents.symbols,
                         original.contents.machine_flags)
        objects.append(relative(folder / name if original.changed else game.build / "arm7" / name, folder))
    if missing := replaced.keys() - found:
        raise UserError(f"No source of the second CPU's program defines {', '.join(sorted(missing))}, which "
                        f"{replaced[min(missing)][0]} replaces.")

    settings = settings_for(layout.sources[0], game.arm7.compile_rules)
    for mod in mods:
        for source in mod.second_cpu:
            block = next((block for block in layout.autoloads if block.name == mod.second_cpu_block), None)
            if block is None:
                raise UserError(f"{mod.name}: the second CPU has no block {mod.second_cpu_block}.",
                                f"There are: {', '.join(block.name for block in layout.autoloads)}.")
            item = f"{mod.name}/{source.path.name}"
            block.items.append(Item("object", item, []))
            target = folder / f"{object_stem(item)}.o"
            headers = ["-i", mod.include.resolve().as_posix()] if mod.include.is_dir() else []
            definitions = [f"-D{macro}" for macro in mod.macros]
            compile_source(game.toolchain / "mwccarm" / settings.compiler, source.path, target,
                           [*settings.flags, *definitions, *headers], game.root)
            objects.append(target.name)
    objects += [relative(game.root / library, folder) for library in layout.libraries]
    write_object_list(folder / "objects.txt", objects)
    (folder / "arm7.lcf").write_text(linker_script(layout, game.arm7.irq_stack_size, game.arm7.system_stack_size),
                                     encoding="utf-8", newline="\n")
    run_metrowerks(game.toolchain / "mwccarm" / game.arm7.linker / "mwldarm.exe",
                   [*game.arm7.link_flags, "@objects.txt", "arm7.lcf", "-o", "arm7.elf"], folder)
    return folder / "arm7.bin"


def relative(path: Path, folder: Path) -> str:
    return Path(os.path.relpath(path, folder)).as_posix()
