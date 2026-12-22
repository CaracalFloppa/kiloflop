"""Write `compile_commands.json`, which tells clangd how each source is compiled. clangd is the part of a code editor
that finds definitions and uses of a name, and shows errors while you type.

clangd reads the game's code as the `lint` check does, with the same flags.
"""
from __future__ import annotations

import json
from pathlib import Path

from kiloflop.build.place import linked_files
from kiloflop.checks.lint import clang_flags
from kiloflop.errors import run
from kiloflop.files import write_if_changed
from kiloflop.game import Game


def main() -> None:
    game = Game.load(Path.cwd())
    sources = {file.entry.source for file in linked_files(game.modules) if not file.entry.source.endswith(".s")}
    commands = [{"directory": game.root.as_posix(), "file": source,
                 "arguments": ["clang", *clang_flags(source, game.compile_settings(source).flags), "-c", source]}
                for source in sorted(sources)]
    write_if_changed(game.root / "compile_commands.json", json.dumps(commands, indent=1) + "\n")


if __name__ == "__main__":
    run(main)
