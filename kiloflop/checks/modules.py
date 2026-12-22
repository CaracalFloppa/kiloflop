"""Is every ARM9 module, the ARM7 program and the packed ROM the original's, byte for byte?"""
from __future__ import annotations

from kiloflop.build.compare import differences
from kiloflop.checks import Report
from kiloflop.checks.tree import Tree


def check(tree: Tree) -> Report:
    game = tree.game
    if found := differences(game):
        return Report("", [found])
    if (game.build / f"{game.name}.nds").read_bytes() != game.read_rom():
        return Report("", [f"build/{game.name}.nds is not the original ROM, although every program in it is. Its other "
                           f"files come from {game.extracted_rom.relative_to(game.root).as_posix()}: delete that "
                           "folder, and run `kiloflop setup` to unpack your ROM again."])
    programs = f"{len(game.modules)} modules{' and the ARM7 program' if game.arm7 else ''}"
    return Report(f"{programs} match, and so does the ROM")
