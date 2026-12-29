"""Link the game with GNU ld: GCC's objects for the game's own code, the original compiler's for everything else.

The linked program is `build/gcc/game.elf`, and its modules are in `build/gcc/build/`. Like compile.py, this step does
not fail when the game does. `build/gcc/errors.txt` says what is wrong: `ninja gcc` stops there, and `ninja check`
reports it.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import struct
from collections import defaultdict
from itertools import pairwise
from pathlib import Path

from kiloflop.build.place import linked_files, own_sources
from kiloflop.errors import UserError, run
from kiloflop.formats.dsd import Module, read_symbols
from kiloflop.formats.elf import Binding, ObjectFile
from kiloflop.game import Game
from kiloflop.gcc.compile import TARGET
from kiloflop.gcc.objects import write_for_gnu
from kiloflop.gcc.script import FAST_MEMORIES, OwnObject, own_object, translate
from kiloflop.gcc.version import GCC, LINKER, missing_gcc
from kiloflop.tools import run_checker

FLAGS = ["-nostdlib", "--gc-sections", "--use-blx", "--no-demangle",
         "--no-check-sections",         # overlays are at the same addresses
         "--no-warn-rwx-segments",
         "--allow-multiple-definition",         # a source can define a function that the ROM's part still has, too
         "--orphan-handling=error"]      # so that nothing is left out without a word

COPY = "memcpy"                          # what GCC calls to copy a structure
WRAPPED_COPY = f"__wrap_{COPY}"          # what the linker makes of such a call with --wrap
# What Thumb code calls for a `switch`, by the size of the entries in its table: these are GCC's own.
SWITCH_HELPERS = [f"__gnu_thumb1_case_{entry}" for entry in ("uqi", "sqi", "uhi", "shi", "si")]


def link(folder: Path, game: Game) -> None:
    stop_on_errors(folder, own_sources(game, linked_files(game.modules)))
    if not game.has_rom:
        return                          # a part of what is linked comes out of the ROM

    # The order stays the original's.
    own, replaced = own_objects(folder, game)
    objects, others = {}, {}
    for name in (game.build / "link" / "objects.txt").read_text(encoding="utf-8").splitlines():
        if name not in replaced:
            copy = folder / "others" / name
            write_for_gnu(ObjectFile.read(game.build / "link" / name), copy)
            others[copy.name] = copy.as_posix()
        path = replaced[name].path if name in replaced else others[Path(name).name]
        objects[path] = replaced[name].module if name in replaced else ""
    script = (game.build / "link" / "arm9.lcf").read_text(encoding="utf-8")
    if copy := fast_copy(folder, game):
        own.append(copy)
        objects[copy.path] = copy.module
    link_objects(folder, game, script, objects, others, own, with_fast_copy=bool(copy))
    write_modules(folder / "build", game.modules, ObjectFile.read(folder / "game.elf"))
    shutil.copytree(game.build / "link" / "config", folder / "config", dirs_exist_ok=True)      # rom.py reads it


def own_objects(folder: Path, game: Game) -> tuple[list[OwnObject], dict[str, OwnObject]]:
    """What GCC made of the game's own sources, and which objects of the original compiler that takes the place of."""
    own, replaced = [], {}
    for source in own_sources(game, linked_files(game.modules)):
        plan = json.loads((game.build / "plan" / f"{source}.json").read_text(encoding="utf-8"))
        own.append(own_object((folder / "obj" / f"{source}.o").as_posix(), plan))
        replaced.update({part["object"]: own[-1] for part in plan["objects"]})
    return own, replaced


def link_objects(folder: Path, game: Game, script: str, objects: dict[str, str], others: dict[str, str],
                 own: list[OwnObject], with_thumb: bool = False, with_fast_copy: bool = False) -> None:
    """Link `folder`/game.elf. `script` is the original linker's, and `others` has the paths of the objects in it.
    `objects` is all of them, each with the module it goes to, or "" for the original compiler's. `with_thumb` says
    that GCC made Thumb code of some, and `with_fast_copy` that `own` has the object of `fast_copy`."""
    names = {symbol.name for module in game.modules for symbol in read_symbols(module.symbols)}
    runtime = [OwnObject(path.as_posix(), "ARM9", {}) for path in make_runtime(folder, with_thumb)]
    script = translate(script, others, [*own, *runtime], sorted(filter(re.compile("_Zn[wa]m").match, names)),
                       second_names(game.modules), game.start_function)
    # Several files can have a copy of an inline function, and GNU ld keeps the first it reads. That has to be the main
    # program's, because an overlay is not in memory all the time. GCC's comes before a library's, which can throw
    # exceptions. ld reads what the script names in the script's order, so the list has to be before everything else.
    check_inline_functions(objects)
    everything = objects | {each.path: "" for each in runtime}
    ordered = sorted(everything, key=lambda path: reading_order(everything[path]))
    inputs = "\n".join(["INPUT(", *(f'"{path}"' for path in ordered), ")"])
    (folder / "game.ld").write_text(f"{inputs}\n{script}", encoding="utf-8", newline="\n")
    flags = [*FLAGS, *([f"--wrap={COPY}"] if with_fast_copy else [])]
    run_gnu([LINKER, *flags, "-T", (folder / "game.ld").as_posix(), "-o", (folder / "game.elf").as_posix()])
    check_constructors(ObjectFile.read(folder / "game.elf"), own)


def fast_copy(folder: Path, game: Game) -> OwnObject | None:
    """Kiloflop's memcpy, if the game wants it and has one of its own for what this one leaves to it."""
    has_own = any(symbol.name == COPY for module in game.modules for symbol in read_symbols(module.symbols))
    if not (game.gcc_fast_copy and has_own):
        return None
    return OwnObject(assemble("runtime_copy.s", folder).as_posix(), "ARM9", {})


def assemble(name: str, folder: Path) -> Path:
    target = (folder / name).with_suffix(".o")
    run_gnu([GCC, *TARGET, "-c", (Path(__file__).parent / name).as_posix(), "-o", target.as_posix()])
    return target


def make_runtime(folder: Path, with_thumb: bool) -> list[Path]:
    """The objects with the functions that GCC's code calls by itself."""
    paths = [assemble(name, folder) for name in ("runtime.s", *(["runtime_thumb.s"] if with_thumb else []))]
    if with_thumb:
        paths.append(folder / "libgcc_switch.o")
        # The rest of the library stays out: the original compiler's has the same functions. GCC finds the library that
        # fits -mthumb. Its debug information would need a place in the linker script.
        run_gnu([GCC, *TARGET, "-mthumb", "-nostdlib", "-r", "-Wl,--strip-debug",
                 *(f"-Wl,--undefined={name}" for name in SWITCH_HELPERS), "-lgcc", "-o", paths[-1].as_posix()])
    return paths


def reading_order(module: str) -> int:
    return 2 if is_overlay(module) else 0 if module else 1


def is_overlay(module: str) -> bool:
    return module not in ("", "ARM9", *FAST_MEMORIES)


def check_inline_functions(objects: dict[str, str]) -> None:
    """Stop if two overlays have a copy of an inline function and the main program has none. One overlay would call the
    other's, which is not there."""
    modules, elsewhere = defaultdict(set), set()
    for path, module in objects.items():
        names = {symbol.name: symbol.binding for symbol in ObjectFile.read(Path(path)).symbols if symbol.section}
        for name, binding in names.items():
            if binding == Binding.WEAK and is_overlay(module):
                modules[name].add(module)
            elif binding != Binding.LOCAL:
                elsewhere.add(name)
    shared = [f"  {name} in {' and '.join(sorted(found))}" for name, found in sorted(modules.items())
              if len(found) > 1 and name not in elsewhere]
    if shared:
        raise UserError("GCC put copies of these inline functions into several overlays, not into the main program:"
                        "\n" + "\n".join(shared),
                        "Move their code out of the header, into a source of the main program.")


def check_constructors(program: ObjectFile, own: list[OwnObject]) -> None:
    """Stop if the sources' static constructors don't run in the original's order. That is the order of the addresses in
    delinks.txt, and the linked program has the lists that are used."""
    marks = {symbol.name: symbol.offset for symbol in program.symbols}
    contents = {section.name: section.data for section in program.sections}
    listed = sorted((each for each in own if each.list_address), key=lambda each: each.list_address)
    for module in dict.fromkeys(each.module for each in listed):
        start, end, base = (marks[f"{module}_{name}"] for name in ("CTOR_START", "CTOR_END", "TEXT_START"))
        functions = [word[0] for word in struct.iter_unpack("<I", contents[module][start - base:end - base])]
        order = []
        for each in listed:
            if each.module == module:
                order += [(functions.index(marks[name]), each) for name in constructor_functions(Path(each.path))
                          if marks[name] in functions]
        for (place, _), (next_place, following) in pairwise(order):
            if next_place < place:
                raise UserError(f"{following.path} makes its variables too early: the original's list of static "
                                f"constructors in {module} has another order.",
                                "This is a fault in Kiloflop's linker script. Please report it.")


def constructor_functions(path: Path) -> list[str]:
    """What an object of GCC's has in its part of the list. GCC names it after the first thing in the source."""
    return [relocation.symbol.name for section in ObjectFile.read(path).sections
            if section.name.startswith(".init_array") for relocation in section.relocations if relocation.symbol.name]


def second_names(modules: list[Module]) -> dict[str, str]:
    """The names that symbols.txt has for a function beside its first one, each with that first one. The original
    linker finds them in the objects, where fit.py put them. GCC's have none."""
    found = {}
    for module in modules:
        symbols = read_symbols(module.symbols)
        first = {symbol.address: symbol.name for symbol in symbols if symbol.is_function}
        found |= {symbol.name: first[symbol.address] for symbol in symbols
                  if symbol.is_label and symbol.address in first}
    return found


def stop_on_errors(folder: Path, sources: list[str]) -> None:
    errors = [text for source in sources
              if (text := (folder / "obj" / f"{source}.errors").read_text(encoding="utf-8"))]
    if errors:
        raise UserError("\n".join(errors), "Each of these compiles with the original compiler only. The game's own "
                        "code has to be C++ that GCC accepts too.")


def run_gnu(command: list[str]) -> None:
    result = run_checker(command)
    if result.returncode:
        missing = sorted(set(re.findall(r"undefined reference to `(.+?)'", result.stderr)))
        raise UserError("The GCC build does not link: nothing defines\n  " + "\n  ".join(missing) if missing
                        else result.stderr.strip())


def write_modules(folder: Path, modules: list[Module], program: ObjectFile) -> None:
    folder.mkdir(exist_ok=True)
    for module in modules:
        write_module(program, "ARM9" if module.name == "main" else module.name, folder / module.binary.name)


def write_module(program: ObjectFile, name: str, path: Path) -> None:
    path.write_bytes(next(section.data for section in program.sections if section.name == name.upper()))


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("errors_file", type=Path)
    errors_file = arguments.parse_args().errors_file
    game = Game.load(Path.cwd())
    errors = ""
    if not missing_gcc(errors_file.parent / "version.txt"):
        try:
            link(errors_file.parent, game)
        except UserError as error:
            errors = str(error)
    errors_file.write_text(errors, encoding="utf-8")


if __name__ == "__main__":
    run(main)
