"""`kiloflop setup`: get everything the build needs that a game's repository doesn't hold.

    the ROM         check your dump and copy it to its place             the path in kiloflop.toml
    programs        download dsd, wibo and the compilers                 toolchain/
    libraries       fetch the public source of each library              vendor/<library>/
    sources         write the files of the game that are made from it    src/lib/ and others
    unpack          let dsd unpack the ROM                               the path in dsd's config
    graph           write build.ninja

It is safe to run again: each part looks at what is there and does only what is missing or out of date.
"""
from __future__ import annotations

import os
from pathlib import Path

from kiloflop.game import Game
from kiloflop.graph import write_graph
from kiloflop.setup.folders import is_current, new_folder
from kiloflop.setup.libraries import fetch_libraries
from kiloflop.setup.programs import install_programs
from kiloflop.setup.sources import write_library_sources
from kiloflop.tools import dsd_path, run_program


def setup(game: Game, dump: Path | None) -> None:
    if dump or game.rom.exists():
        copy_rom(game, dump)                            # first, because a wrong ROM is worth knowing at once
    install_programs(game.toolchain)
    fetch_libraries(game)
    write_library_sources(game)
    unpack_rom(game)
    write_graph(game)
    print("Ready. Run `ninja` to build the game, now and after every change.")


def copy_rom(game: Game, dump: Path | None) -> None:
    contents = game.read_rom(dump)
    if dump and not (game.rom.exists() and game.rom.samefile(dump)):
        game.rom.parent.mkdir(parents=True, exist_ok=True)
        partial = game.rom.with_suffix(".partial")
        partial.write_bytes(contents)
        os.replace(partial, game.rom)


def unpack_rom(game: Game) -> None:
    folder = game.extracted_rom
    if not is_current(folder, game.rom_sha1):
        game.read_rom()
        print("Unpacking the ROM")
        with new_folder(folder, game.rom_sha1) as unpacked:
            run_program(dsd_path(game.toolchain), "rom", "extract", "--rom", game.rom, "--output-path", unpacked)
