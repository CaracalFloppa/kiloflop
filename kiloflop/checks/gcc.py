"""Does the game's own code compile with GCC, and does the result link? kiloflop/gcc/ does the work."""
from __future__ import annotations

from kiloflop.checks import Report, Skipped
from kiloflop.checks.tree import Tree
from kiloflop.gcc.version import missing_gcc


def check(tree: Tree) -> Report:
    folder = tree.game.build / "gcc"
    if missing := missing_gcc(folder / "version.txt"):
        raise Skipped(missing)
    errors = (folder / "errors.txt").read_text(encoding="utf-8")
    version = (folder / "version.txt").read_text(encoding="utf-8")
    linked = "links" if tree.game.has_rom else "compiles. Not linked: that needs your ROM"
    return Report(f"{linked}, with GCC {version}" if not errors else "", errors.splitlines())
