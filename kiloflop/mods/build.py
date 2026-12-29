"""`kiloflop mod`: build a game with one mod or several. Their order is the order they are given in.

    BUILD/objects/<mod>/    the mods' objects           BUILD/include/  copies of headers: see headers.py
    BUILD/link/             the changed objects of the game, and the link as in the game's own build/link/. With --gcc,
                            as in build/gcc/
    BUILD/arm7/             the program of the second CPU, if a mod changes it
    BUILD/<game>-<mods>.nds
"""
from __future__ import annotations

import argparse
import os
import shlex
from collections.abc import Callable
from pathlib import Path

from kiloflop.build.link import link
from kiloflop.build.place import linked_files, write_link_config
from kiloflop.build.rom import write_rom, write_rom_config
from kiloflop.errors import UserError
from kiloflop.formats.elf import ObjectFile, write_object
from kiloflop.game import Game
from kiloflop.gcc.objects import EABI_VERSION_5, write_for_gnu
from kiloflop.mods.addresses import check_addresses
from kiloflop.mods.arm7 import build_arm7
from kiloflop.mods.compile import compile_mods
from kiloflop.mods.declarations import read_declarations
from kiloflop.mods.description import Mod, read_mods
from kiloflop.mods.memory import (
    add_block,
    cache_padding,
    check_memory,
    fill_fast_memory,
    have_block_loaded,
    order_code,
    place_mods,
)
from kiloflop.mods.objects import Program, add_mods, check_thumb_calls, write_changed
from kiloflop.mods.overlays import add_overlays, add_to_table, check_room, overlay_before, overlay_count, own_overlays
from kiloflop.mods.with_gcc import GccGame, GccOptions, write_plain

START_OF_FREE_MEMORY = "SDK_MAIN_ARENA_LO"       # as NitroSDK calls it: see build/script.py


def add_arguments(command: argparse.ArgumentParser) -> None:
    command.add_argument("mods", type=Path, nargs="+", metavar="MOD", help="a mod's folder, with its mod.json")
    command.add_argument("--out", type=Path, required=True, help="a folder for everything that is built")
    command.add_argument("--with", dest="extra", type=names, default=set(), metavar="A,B",
                         help="turn these switches of the mods on")
    command.add_argument("--without", type=names, default=set(), metavar="A,B", help="turn these off")
    command.add_argument("--only", type=names, metavar="A,B", help="build just the sources of these names")
    kind = command.add_mutually_exclusive_group()
    kind.add_argument("--hybrid", action="store_true",
                      help="keep every address of the original game, and compile the mods with GCC")
    kind.add_argument("--gcc", action="store_true", help="compile the game's own code and the mods with GCC")
    command.add_argument("--gcc-flags", default="", metavar="FLAGS",
                         help="more flags for the game's code, such as '-mthumb -Os'")
    command.add_argument("--gcc-fast-flags", default="", metavar="FLAGS",
                         help="more flags for the sources that have code in the fast memory")
    command.add_argument("--patches-applied", action="store_true",
                         help="the game's folder has the mods' changes to the game's own files already")


def names(text: str) -> set[str]:
    return {name for name in text.split(",") if name}


def build_mods(game: Game, options: argparse.Namespace) -> None:
    """Build the ROM into the folder `options.out`."""
    mods = read_mods([folder.resolve() for folder in options.mods], options.extra, options.without, options.only,
                     options.gcc)
    out = options.out.resolve()
    if out == game.build or out.is_relative_to(game.root) and not out.is_relative_to(game.build):
        raise UserError(f"{out} is a folder of the game's own.", "Give --out a new one, such as build/mod.")
    if game.root in (mod.folder for mod in mods):
        raise UserError(f"{game.root} is the game's own folder, and not a mod's.", "Move the mod to one of its own.")
    if (options.gcc_flags or options.gcc_fast_flags) and not options.gcc:
        raise UserError("--gcc-flags and --gcc-fast-flags are for --gcc.", "Add --gcc.")
    check_patches(mods, options)
    if not (game.build / "link" / "game.elf").is_file():
        raise UserError(f"{game.root} is not built yet.", "Run `ninja` there first.")
    os.chdir(game.root)                         # the flags of the compiler have paths from there

    # The game and the mods, with everything changed that the mods declare.
    declared = read_declarations([source for mod in mods for source in mod.sources])
    overlays = own_overlays(game, mods)
    macros = [f"MOD_OVERLAY_FIRST={overlay_count(game)}", f"MOD_OVERLAY_COUNT={len(overlays)}"]
    if options.gcc:
        fast_flags = shlex.split(options.gcc_fast_flags)
        gcc_game = GccGame(game, out / "link", GccOptions(tuple(shlex.split(options.gcc_flags)), tuple(fast_flags)))
        gcc_game.compile(mods, declared)
        program = gcc_game.program(compile_mods(game, mods, out, macros, with_gcc=True, gcc_only=fast_flags))
    else:
        program = Program.read(game, compile_mods(game, mods, out, macros, with_gcc=options.hybrid))
    if not options.hybrid:                      # there, the game's code stays where it is
        check_addresses(game, mods, program.mods)
    say(add_mods(program, declared, mods))
    if options.hybrid:
        check_thumb_calls(program, game)

    # Where the mods go.
    script = (game.build / "link" / "arm9.lcf").read_text(encoding="utf-8")
    if overlays:
        script = add_overlays(script, overlays, overlay_before(game, mods, overlays))
    if options.hybrid:
        script = add_block(script)
    place_mods(program, script, [module.name for module in game.modules] if options.hybrid else [])
    symbols = ObjectFile.read(game.build / "link" / "game.elf").symbols
    original = {symbol.name: symbol.offset for symbol in symbols}
    if not options.hybrid:
        used = (gcc_game.fast_memory_used(program, script) if options.gcc
                else original["ITCM_TEXT_END"] - original["ITCM_TEXT_START"])
        say(fill_fast_memory(program, mods, used))
    if options.gcc:
        script, report = order_code(program, mods, script, gcc_game.names_in_fast_memory)
        say(report)

    # The link, and the ROM.
    link_folder = out / "link"
    link_folder.mkdir(parents=True, exist_ok=True)
    write_link_config(game, linked_files(game.modules), link_folder / "config")
    if options.gcc:
        written = write_mods(program, out, write_for_gnu_ld)
        modules = [source.module for source in program.mods]
        gcc_game.link(program, dict(zip(written, modules, strict=True)), script, overlays)
    else:
        objects = write_changed(program, game.build / "link", link_folder / "game")
        objects += write_mods(program, out, write_for_original)
        if not options.hybrid:
            modules = [module.name for module in game.modules if "tcm" not in module.name]
            objects.append(link_folder / "padding.o")
            write_for_original(cache_padding(program, symbols, modules), objects[-1])
        (link_folder / "objects.txt").write_text("".join(f"{path.as_posix()}\n" for path in objects),
                                                 encoding="utf-8", newline="\n")
        (link_folder / "arm9.lcf").write_text(script, encoding="utf-8", newline="\n")
        link(game, link_folder)
    addresses = {symbol.name: symbol.offset for symbol in ObjectFile.read(link_folder / "game.elf").symbols}
    say(check_room(game, overlays, addresses))
    say(check_memory(program, addresses[START_OF_FREE_MEMORY] - original[START_OF_FREE_MEMORY], game.memory_for_mods))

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


def say(lines: list[str]) -> None:
    for line in lines:
        print(line)


def check_patches(mods: list[Mod], options: argparse.Namespace) -> None:
    patched = [f"  {mod.name}: {path}" for mod in mods for path in mod.patches]
    if patched and options.hybrid:
        raise UserError("These mods change files of the game:\n" + "\n".join(patched) + "\n--hybrid can't have that, "
                        "because it keeps every address of the original.", "Replace the functions with MOD_REPLACES.")
    if patched and not options.patches_applied:
        raise UserError("These mods change files of the game:\n" + "\n".join(patched), "Apply the patches in their "
                        "code/patches/ to the game's folder, run `ninja` there, and then this with --patches-applied.")


def write_mods(program: Program, out: Path, write: Callable[[ObjectFile, Path], None]) -> list[Path]:
    """Write the mods' objects as the linker takes them, in the mods' order."""
    written = []
    for source, made in program.mods.items():
        path = out / "link" / source.mod / Path(source.name).parent / f"mod_{source.path.stem}.o"
        sections = [section for section in made.sections if section.is_loaded]
        symbols = [symbol for symbol in made.symbols if symbol.section is None or symbol.section.is_loaded]
        write(ObjectFile(made.machine_flags, sections, symbols), path)
        written.append(path)
    return written


def write_for_original(made: ObjectFile, path: Path) -> None:
    write_object(path, made.sections, made.symbols, made.machine_flags)


def write_for_gnu_ld(made: ObjectFile, path: Path) -> None:
    is_from_gcc = made.machine_flags >= EABI_VERSION_5
    (write_plain if is_from_gcc else write_for_gnu)(made, path)
