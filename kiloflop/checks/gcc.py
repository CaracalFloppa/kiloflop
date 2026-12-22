"""Does the game's own code compile with GCC, and does the result link? kiloflop/gcc/ does the work."""
from __future__ import annotations

from kiloflop.build.place import linked_files, own_sources
from kiloflop.checks import Report, Skipped
from kiloflop.checks.tree import Tree
from kiloflop.gcc.version import missing_gcc


def check(tree: Tree) -> Report:
    folder = tree.game.build / "gcc"
    if missing := missing_gcc(folder / "version.txt"):
        raise Skipped(missing)
    errors = (folder / "errors.txt").read_text(encoding="utf-8")
    version = (folder / "version.txt").read_text(encoding="utf-8")
    if errors:
        return Report(0, "", errors.splitlines())
    sources = own_sources(tree.game, linked_files(tree.game.modules))
    linked = " and link" if tree.game.has_rom else ". Not linked, which needs your ROM"
    return Report(len(sources), f"{len(sources)} sources compile with GCC {version}{linked}")
