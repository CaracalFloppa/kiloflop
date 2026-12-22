"""The `kiloflop` command."""
from __future__ import annotations

import argparse

from kiloflop.errors import run
from kiloflop.game import Game
from kiloflop.graph import write_graph


def graph(_options: argparse.Namespace) -> None:
    write_graph(Game.find())


def main() -> None:
    parser = argparse.ArgumentParser(prog="kiloflop", description="Build and check a Nintendo DS decompilation.")
    commands = parser.add_subparsers(metavar="COMMAND", required=True)
    command = commands.add_parser("graph", help="write build.ninja; after that, `ninja` builds the game")
    command.set_defaults(run=graph)
    options = parser.parse_args()
    run(lambda: options.run(options))
