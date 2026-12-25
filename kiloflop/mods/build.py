"""`kiloflop mod`: build a game with one mod or several. Their order is the order they are given in.

    BUILD/objects/<mod>/    the mods' objects           BUILD/include/  copies of headers: see headers.py
    BUILD/link/             the changed objects of the game, and the link as in the game's own build/link/
    BUILD/arm7/             the program of the second CPU, if a mod changes it
    BUILD/<game>-<mods>.nds
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from kiloflop.build.link import link
from kiloflop.build.place import linked_files, write_link_config
from kiloflop.build.rom import write_rom, write_rom_config
from kiloflop.errors import UserError
from kiloflop.formats.elf import ObjectFile, write_object
from kiloflop.game import Game
from kiloflop.mods.arm7 import build_arm7
from kiloflop.mods.compile import compile_mods
from kiloflop.mods.declarations import read_declarations
from kiloflop.mods.description import Mod, read_mods
from kiloflop.mods.memory import add_block, cache_padding, check_memory, fill_fast_memory, have_block_loaded, place_mods
from kiloflop.mods.objects import Program, add_mods, check_thumb_calls, write_changed
from kiloflop.mods.overlays import add_overlays, add_to_table, check_room, overlay_before, overlay_count, own_overlays

START_OF_FREE_MEMORY = "SDK_MAIN_ARENA_LO"       # as NitroSDK calls it: see build/script.py


def add_arguments(command: argparse.ArgumentParser) -> None:
    command.add_argument("mods", type=Path, nargs="+", metavar="MOD", help="a mod's folder, with its mod.json")
    command.add_argument("--out", type=Path, required=True, help="a folder for everything that is built")
    command.add_argument("--with", dest="extra", type=names, default=set(), metavar="A,B",
                         help="turn these switches of the mods on")
    command.add_argument("--without", type=names, default=set(), metavar="A,B", help="turn these off")
    command.add_argument("--only", type=names, metavar="A,B", help="build just the sources of these names")
    command.add_argument("--hybrid", action="store_true",
                         help="keep every address of the original game, and compile the mods with GCC")
    command.add_argument("--patches-applied", action="store_true",
                         help="the game's folder has the mods' changes to the game's own files already")


def names(text: str) -> set[str]:
    return {name for name in text.split(",") if name}


def build_mods(game: Game, options: argparse.Namespace) -> None:
    """Build the ROM into the folder `options.out`."""
    mods = read_mods([folder.resolve() for folder in options.mods], options.extra, options.without, options.only)
    out = options.out.resolve()
    if out == game.build or game.root in (out, *(mod.folder for mod in mods)):
        raise UserError(f"{out} is a folder of the game's own.", "Give --out a new one.")
    check_patches(mods, options)
    os.chdir(game.root)                         # the flags of the compiler have paths from there

    sources = [source for mod in mods for source in mod.sources]
    overlays = own_overlays(game, mods)
    macros = [f"MOD_OVERLAY_FIRST={overlay_count(game)}", f"MOD_OVERLAY_COUNT={len(overlays)}"]
    program = Program.read(game, compile_mods(game, mods, out, options.hybrid, macros))
    for line in add_mods(program, read_declarations(sources), mods):
        print(line)
    if options.hybrid:
        check_thumb_calls(program, game)

    link_folder = out / "link"
    script = (game.build / "link" / "arm9.lcf").read_text(encoding="utf-8")
    if overlays:
        script = add_overlays(script, overlays, overlay_before(game, mods, overlays))
    if options.hybrid:
        script = add_block(script)
    place_mods(program, script, [module.name for module in game.modules] if options.hybrid else [])
    original = addresses_in(game.build / "link" / "game.elf")
    if not options.hybrid:                      # there, the game's code stays where it is
        used = original["ITCM_TEXT_END"] - original["ITCM_TEXT_START"]
        for line in fill_fast_memory(program, mods, used):
            print(line)
    objects = write_objects(program, game, out)
    if not options.hybrid:
        padding = cache_padding(program, ObjectFile.read(game.build / "link" / "game.elf").symbols,
                                [module.name for module in game.modules if "tcm" not in module.name])
        write_object(link_folder / "padding.o", padding.sections, padding.symbols, padding.machine_flags)
        objects.append(link_folder / "padding.o")
    (link_folder / "objects.txt").write_text("".join(f"{path.as_posix()}\n" for path in objects), encoding="utf-8",
                                             newline="\n")
    (link_folder / "arm9.lcf").write_text(script, encoding="utf-8", newline="\n")
    write_link_config(game, linked_files(game.modules), link_folder / "config")
    link(game, link_folder)
    addresses = addresses_in(link_folder / "game.elf")
    taken = addresses[START_OF_FREE_MEMORY] - original[START_OF_FREE_MEMORY]
    for line in check_room(game, overlays, addresses) + check_memory(program, taken, game.memory_for_mods):
        print(line)

    arm7 = game.build / "arm7" / "arm7.bin"
    if any(mod.second_cpu for mod in mods):
        arm7 = build_arm7(game, mods, out / "arm7")
    write_rom_config(game, link_folder, arm7)
    add_to_table(link_folder, overlays, addresses)
    if options.hybrid:
        have_block_loaded(link_folder, addresses)
    rom = out / f"{game.name}-{'-'.join(mod.name for mod in mods)}.nds"
    write_rom(game, link_folder, rom)
    print(rom)


def addresses_in(program: Path) -> dict[str, int]:
    return {symbol.name: symbol.offset for symbol in ObjectFile.read(program).symbols}


def check_patches(mods: list[Mod], options: argparse.Namespace) -> None:
    patched = [f"  {mod.name}: {path}" for mod in mods for path in mod.patches]
    if patched and options.hybrid:
        raise UserError("These mods change files of the game:\n" + "\n".join(patched) + "\n--hybrid can't have that, "
                        "because it keeps every address of the original.", "Replace the functions with MOD_REPLACES.")
    if patched and not options.patches_applied:
        raise UserError("These mods change files of the game:\n" + "\n".join(patched), "Apply the patches in their "
                        "code/patches/ to the game's folder, run `ninja` there, and then this with --patches-applied.")


def write_objects(program: Program, game: Game, out: Path) -> list[Path]:
    """Write all that is not the game's as it was. Returns every object, in the linker's order."""
    objects = write_changed(program, game.build / "link", out / "link" / "game")
    for source, made in program.mods.items():
        path = out / "link" / source.mod / Path(source.name).parent / f"mod_{source.path.stem}.o"
        write_object(path, [section for section in made.sections if section.is_loaded],
                     [symbol for symbol in made.symbols if symbol.section is None or symbol.section.is_loaded],
                     made.machine_flags)
        objects.append(path)
    return objects
