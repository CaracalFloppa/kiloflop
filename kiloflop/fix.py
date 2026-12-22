"""`kiloflop fix`: lay out the game's own code as `.clang-format` says. It is the one check whose problems a program can
repair without knowing what the code should mean.

It uses the clang-format that came with Kiloflop, as the check does. Another version may lay out some lines differently.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import clang_format

from kiloflop.checks.format import FILES_AT_ONCE
from kiloflop.checks.tree import Tree
from kiloflop.errors import UserError
from kiloflop.game import Game


def fix(game: Game, file: Path | None) -> None:
    files = Tree(game).own_code()
    if file:
        name = game.path_inside(file)
        if name not in files:
            raise UserError(f"{name} is not a file of the project's own code.",
                            "`own_code` under [checks] in kiloflop.toml says which files are.")
        files = [name]
    changed = lay_out(game, files)
    print("\n".join(changed) or "Nothing to change.")


def lay_out(game: Game, files: list[str]) -> list[str]:
    """Format these files. Returns those that were changed."""
    if not (game.root / ".clang-format").is_file():
        raise UserError(f"There is no .clang-format in {game.root}, so there is no layout to follow.")
    program = clang_format.get_executable("clang-format")
    before = {file: (game.root / file).read_bytes() for file in files}
    for start in range(0, len(files), FILES_AT_ONCE):
        result = subprocess.run([program, "-i", *files[start:start + FILES_AT_ONCE]], cwd=game.root,
                                capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode:
            raise UserError(result.stderr.strip())
    return [file for file in files if (game.root / file).read_bytes() != before[file]]
