"""Is every ARM9 module, the ARM7 program and the packed ROM the original's, byte for byte?"""
from __future__ import annotations

from kiloflop.build.compare import differences
from kiloflop.checks import Report
from kiloflop.checks.tree import Tree
from kiloflop.errors import UserError
from kiloflop.tools import dsd_path, run_program


def check(tree: Tree) -> Report:
    game = tree.game
    if found := differences(game):
        return Report(0, "", [found])
    try:                                                # the modules are right here, so only a hash can be wrong
        run_program(dsd_path(game.toolchain), "check", "modules", "--fail", "--config-path",
                    game.build / "link" / "config" / "config.yaml")
    except UserError as error:
        config = game.dsd_config.relative_to(game.root).as_posix()
        wrong = [line for line in str(error).splitlines() if not line.endswith(": OK")]
        return Report(0, "", [f"Every module matches, but a `hash` in {config} is out of date. dsd says:", *wrong])
    rom = game.build / f"{game.name}.nds"
    if rom.read_bytes() != game.read_rom():
        rom, unpacked = (path.relative_to(game.root).as_posix() for path in (rom, game.unpacked_rom))
        return Report(0, "", [f"{rom} is not the original ROM, although every program in it is. Its "
                              f"other files come from {unpacked}: delete that folder, and run `kiloflop setup` to "
                              "unpack your ROM again."])
    programs = f"{len(game.modules)} modules{' and the ARM7 program' if game.arm7 else ''}"
    return Report(len(game.modules), f"{programs} match, and so does the ROM")
