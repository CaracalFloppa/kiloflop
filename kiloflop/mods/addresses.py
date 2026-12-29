"""Look for addresses that a mod has as numbers. The mod itself moves the game, so they are wrong already.

What counts as one is the same as for the game: checks/addresses.py. An exception is in `mod.json`.
"""
from __future__ import annotations

import os
from pathlib import Path

from kiloflop.checks.addresses import Original, find_in_text, line_about, numbers, without_exceptions
from kiloflop.checks.tree import SOURCES
from kiloflop.errors import UserError
from kiloflop.formats.elf import ObjectFile
from kiloflop.game import Game
from kiloflop.mods.description import DESCRIPTION, Mod, Source


def check_addresses(game: Game, mods: list[Mod], objects: dict[Source, ObjectFile]) -> None:
    original = Original(game.modules, game.start_function)
    lines = []
    for mod in mods:
        texts = [source.path for source in mod.sources] + sorted(mod.include.rglob("*"))
        written = [found for path in texts if path.suffix in SOURCES and path.is_file()
                   for found in find_in_text(original, path_in(mod, path),
                                             path.read_text(encoding="utf-8", errors="replace"))]
        linked = [found for source in mod.sources
                  for found in numbers(original, path_in(mod, source.path), "", objects[source])]
        own = {found.file for found in linked}
        found, _ = without_exceptions(written, linked, own, mod.fixed_addresses)
        lines += [f"  {mod.name}: {line_about(each)}" for each in found if each.sure]
    if lines:
        raise UserError("These mods have addresses of the original game as numbers, and a mod moves what is there:\n"
                        + "\n".join(lines),
                        'If a number is no address, or has to be this one, name it under "fixed_addresses" in the '
                        f"mod's {DESCRIPTION}. --hybrid keeps every address of the original.")


def path_in(mod: Mod, path: Path) -> str:
    """As it is in the mod's folder: code/src/arm9/hens.cpp."""
    return Path(os.path.relpath(path, mod.folder)).as_posix()
