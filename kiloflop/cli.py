"""The `kiloflop` command."""
from __future__ import annotations

import argparse
import errno
import os
import sys
from pathlib import Path

from kiloflop.diff import show_diff
from kiloflop.errors import run
from kiloflop.fix import fix
from kiloflop.game import Game
from kiloflop.matching.cli import add_arguments as add_match_arguments
from kiloflop.mods.build import add_arguments, build_mods
from kiloflop.rename import rename
from kiloflop.setup.run import next_step, setup
from kiloflop.setup.sources import record_library_file
from kiloflop.shift import shift


def main() -> None:
    parser = argparse.ArgumentParser(prog="kiloflop", description="Build and check a Nintendo DS decompilation.")
    commands = parser.add_subparsers(metavar="COMMAND", required=True)

    command = commands.add_parser("setup", help="get everything ready to build; safe to run again")
    command.add_argument("rom", type=Path, nargs="?", help="your own dump of the game, which is copied to its place")
    command.add_argument("--without-rom", action="store_true", help="get everything else, to check the code but not "
                                                                    "build the game")
    command.set_defaults(run=run_setup)

    command = commands.add_parser("diff", help="compare a source, or one function of it, with the original")
    command.add_argument("source", type=Path, nargs="?", help="only this one, and not every source of the game")
    command.add_argument("function", nargs="?", help="its name, or a part of it")
    command.add_argument("--version", default="", help="compare with this version of the game: a [[version]] in "
                                                       "kiloflop.toml")
    command.set_defaults(run=lambda game, options: show_diff(game.in_version(options.version), options.source,
                                                             options.function))

    add_match_arguments(commands.add_parser("match", help="help with the work on one function, from the ROM's "
                                                          "instructions to a source that matches"))

    command = commands.add_parser("mod", help="build the game with your own changes, from a folder of its own")
    add_arguments(command)
    command.set_defaults(run=build_mods)

    command = commands.add_parser("shift", help="build a ROM in which all code and data lie elsewhere, to see that "
                                                "nothing counts on their old addresses")
    command.add_argument("--version", default="", help="shift this version of the game: a [[version]] in "
                                                       "kiloflop.toml")
    command.set_defaults(run=lambda game, options: shift(game.in_version(options.version)))

    command = commands.add_parser("fix", help="lay out the code as the `format` check wants it")
    command.add_argument("file", type=Path, nargs="?", help="one file, and not all of the project's own code")
    command.set_defaults(run=lambda game, options: fix(game, options.file))

    command = commands.add_parser("rename", help="give a function, variable or class another name everywhere")
    command.add_argument("old", help="func_ov002_02123456, Chicken or Chicken::lay")
    command.add_argument("new")
    command.add_argument("--symbols-only", action="store_true", help="leave the sources alone: an editor renamed it")
    command.set_defaults(run=lambda game, options: rename(game, options.old, options.new, options.symbols_only))

    command = commands.add_parser("library", help="record how a file differs from the library's own")
    command.add_argument("file", type=Path)
    command.add_argument("original", type=Path, nargs="?", help="the library's file, vendor/..., for a new one")
    command.add_argument("second", type=Path, nargs="?", help="another library's file that it has lines of, vendor/...")
    command.set_defaults(run=lambda game, options: record_library_file(game, options.file, options.original,
                                                                      options.second))

    options = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)         # in a log too, messages and errors keep their order
    try:
        run(lambda: options.run(Game.find(), options))
    except OSError as error:
        if not output_is_closed(error):
            raise
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())      # Python writes the rest when it ends
        sys.exit(1)


def output_is_closed(error: OSError) -> bool:
    """Whether what reads the output has enough of it, such as `head`. Windows only calls the write invalid."""
    return isinstance(error, BrokenPipeError) or (
        os.name == "nt" and error.errno == errno.EINVAL and error.filename is None)


def run_setup(game: Game, options: argparse.Namespace) -> None:
    setup(game, options.rom, options.without_rom)
    print(next_step(game))
