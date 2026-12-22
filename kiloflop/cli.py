"""The `kiloflop` command."""
from __future__ import annotations

import argparse
import re
import sys
from importlib.metadata import version
from pathlib import Path

from kiloflop.diff import show_diff
from kiloflop.errors import UserError, run
from kiloflop.fix import fix
from kiloflop.game import Game
from kiloflop.graph import write_graph
from kiloflop.rename import rename
from kiloflop.setup.run import setup
from kiloflop.setup.sources import record_library_file


def main() -> None:
    parser = argparse.ArgumentParser(prog="kiloflop", description="Build and check a Nintendo DS decompilation.")
    commands = parser.add_subparsers(metavar="COMMAND", required=True)

    command = commands.add_parser("setup", help="get everything ready to build; safe to run again")
    command.add_argument("rom", type=Path, nargs="?", help="your own dump of the game, which is copied to its place")
    command.add_argument("--without-rom", action="store_true", help="get everything else, to check the code but not "
                                                                    "build the game")
    command.set_defaults(run=lambda game, options: setup(game, options.rom, options.without_rom))

    command = commands.add_parser("graph", help="write build.ninja (ninja does this itself when the config changes)")
    command.set_defaults(run=lambda game, _options: write_graph(game))

    command = commands.add_parser("diff", help="compare a source, or one function of it, with the original")
    command.add_argument("source", type=Path)
    command.add_argument("function", nargs="?", help="its name, or a part of it")
    command.set_defaults(run=lambda game, options: show_diff(game, options.source, options.function))

    command = commands.add_parser("fix", help="lay out the code as the `format` check wants it")
    command.add_argument("file", type=Path, nargs="?", help="one file, and not all of the project's own code")
    command.set_defaults(run=lambda game, options: fix(game, options.file))

    command = commands.add_parser("rename", help="give a function, variable or class another name everywhere")
    command.add_argument("old", help="func_ov002_0218d204, Chicken or Chicken::lay")
    command.add_argument("new")
    command.add_argument("--symbols-only", action="store_true", help="leave the sources alone: an editor renamed it")
    command.set_defaults(run=lambda game, options: rename(game, options.old, options.new, options.symbols_only))

    command = commands.add_parser("library", help="record how a file differs from the library's own")
    command.add_argument("file", type=Path)
    command.add_argument("original", type=Path, nargs="?", help="the library's file, vendor/..., for a new one")
    command.set_defaults(run=lambda game, options: record_library_file(game, options.file, options.original))

    options = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)         # in a log too, messages and errors keep their order
    run(lambda: options.run(checked_game(), options))


def checked_game() -> Game:
    """The game around the current folder, if this is the version of Kiloflop it asks for."""
    game = Game.find()
    requirements = game.root / "requirements.txt"
    wanted = re.search(r"^kiloflop\b.*?(?:==|kiloflop-)(\d[\w.]*?)(?:-py3|\s|$)",
                       requirements.read_text(encoding="utf-8") if requirements.is_file() else "", re.M)
    if wanted and wanted[1] != version("kiloflop"):
        raise UserError(f"This checkout needs Kiloflop {wanted[1]}, but this is {version('kiloflop')}.",
                        "Run: pip install -r requirements.txt")
    return game
