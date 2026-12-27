"""Go through the parts of `kiloflop setup`, in order. As a program, this is the first step of the build."""
from __future__ import annotations

import argparse
import hashlib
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
    if not without_rom:                                 # first, because a wrong ROM is worth knowing at once
        if dump:
            copy_rom(version_of(game, dump), dump)
        else:
            for version in game.versions:
                if version.rom.exists():
                    version.read_rom()
    fetch_libraries(game)
    install_programs(game.toolchain)
    write_library_sources(game)
    if not without_rom:
        for version in [each for each in game.versions if each.rom.exists() or each.has_rom] or [game]:
            unpack_rom(version)
    write_graph(game)


def next_step(game: Game) -> str:
    others = [f"`ninja {each.version}` builds {each.title}." for each in game.versions[1:] if each.has_rom]
    if game.has_rom:
        return " ".join(["Ready. Run `ninja` to build the game, now and after every change. Run `ninja check` before "
                         "you share one.", *others])
    if others:
        return " ".join(["Ready.", *others, f"There is no ROM of {game.title}, which `ninja` alone would build."])
    return ("Ready, without a ROM. `ninja check` runs every check that doesn't need one. To build the game, run "
            f"`kiloflop setup PATH` with the path of your own dump of {game.title}.")


def version_of(game: Game, dump: Path) -> Game:
    """The version of the game that somebody's dump is of."""
    if not game.other_versions or not dump.is_file():
        return game                                     # read_rom says what is wrong with it, if anything is
    sha1 = hashlib.sha1(dump.read_bytes()).hexdigest()
    for version in game.versions:
        if version.rom_sha1 == sha1:
            return version
    wanted = "\n".join(f"  {version.rom_sha1}  {version.title}" for version in game.versions)
    raise UserError(f"{dump} is none of the ROMs this project was made from.\n  {sha1}  is its SHA-1. Wanted is one "
                    f"of:\n{wanted}", "Dump it from the cartridge. Yours may be another region or release, or a "
                    "changed, trimmed or zipped copy.")


def copy_rom(game: Game, dump: Path) -> None:
    contents = game.read_rom(dump)
    if not (game.rom.exists() and game.rom.samefile(dump)):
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
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("--needs-rom", metavar="VERSION", help="stop if there is no ROM of this version")
    wanted = arguments.parse_args().needs_rom
    game = Game.find()
    if wanted is not None:
        game.in_version(wanted).read_rom()
    setup(game, None, without_rom=not any(version.has_rom or version.rom.exists() for version in game.versions))
    if wanted is not None:
        print("The ROM is unpacked now. Run the same command again to build from it.")


if __name__ == "__main__":
    run(main)
