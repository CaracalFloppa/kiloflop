"""Go through the parts of `kiloflop setup`, in order. As a program, this is the first step of the build."""
from __future__ import annotations

import os
from pathlib import Path

from kiloflop.errors import UserError, run
from kiloflop.game import Game
from kiloflop.graph import write_graph
from kiloflop.setup.folders import is_current, new_folder
from kiloflop.setup.libraries import fetch_libraries
from kiloflop.setup.programs import install_programs
from kiloflop.setup.sources import write_library_sources
from kiloflop.tools import dsd_path, run_program


def setup(game: Game, dump: Path | None, without_rom: bool = False) -> None:
    if dump and without_rom:
        raise UserError(f"--without-rom makes no use of a ROM, and you named {dump}.", "Leave out one of the two.")
    if not without_rom and (dump or game.rom.exists()):
        copy_rom(game, dump)                            # first, because a wrong ROM is worth knowing at once
    fetch_libraries(game)
    install_programs(game.toolchain)
    write_library_sources(game)
    if not without_rom:
        unpack_rom(game)
    write_graph(game)


def next_step(game: Game) -> str:
    if game.has_rom:
        return ("Ready. Run `ninja` to build the game, now and after every change. Run `ninja check` before you share "
                "one.")
    return ("Ready, without a ROM. `ninja check` runs every check that doesn't need one. To build the game, run "
            f"`kiloflop setup PATH` with the path of your own dump of {game.title}.")


def copy_rom(game: Game, dump: Path | None) -> None:
    contents = game.read_rom(dump)
    if dump and not (game.rom.exists() and game.rom.samefile(dump)):
        game.rom.parent.mkdir(parents=True, exist_ok=True)
        partial = game.rom.with_suffix(".partial")
        partial.write_bytes(contents)
        os.replace(partial, game.rom)


def unpack_rom(game: Game) -> None:
    folder = game.unpacked_rom
    if not is_current(folder, game.rom_sha1):
        game.read_rom()
        print("Unpacking the ROM")
        with new_folder(folder, game.rom_sha1) as unpacked:
            run_program(dsd_path(game.toolchain), "rom", "extract", "--rom", game.rom, "--output-path", unpacked)


def main() -> None:
    game = Game.find()
    setup(game, None, without_rom=not game.has_rom and not game.rom.exists())


if __name__ == "__main__":
    run(main)
