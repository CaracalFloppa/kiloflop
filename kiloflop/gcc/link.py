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
import subprocess
from pathlib import Path

from kiloflop.build.place import linked_files, own_sources
from kiloflop.errors import UserError, run
from kiloflop.formats.dsd import Module, read_symbols
from kiloflop.formats.elf import ObjectFile
from kiloflop.game import Game
from kiloflop.gcc.compile import TARGET
from kiloflop.gcc.objects import write_for_gnu
from kiloflop.gcc.script import OwnObject, own_object, translate
from kiloflop.gcc.version import GCC, LINKER, missing_gcc

FLAGS = ["-nostdlib", "--gc-sections", "--use-blx", "--no-demangle",
         "--no-check-sections",         # overlays are at the same addresses
         "--no-warn-rwx-segments",
         "--allow-multiple-definition",         # a source can define a function that the ROM's part still has, too
         "--orphan-handling=error"]      # so that nothing is left out without a word


def link(folder: Path, game: Game) -> None:
    sources = own_sources(game, linked_files(game.modules))
    stop_on_errors(folder, sources)
    if not game.has_rom:
        return                          # a part of what is linked comes out of the ROM

    own, replaced = [], {}                              # the original compiler's object -> GCC's
    for source in sources:
        plan = json.loads((game.build / "plan" / f"{source}.json").read_text(encoding="utf-8"))
        own.append(own_object((folder / "obj" / f"{source}.o").as_posix(), plan))
        replaced.update({part["object"]: own[-1].path for part in plan["objects"]})

    # The order stays the original's: when several files define an inline function, the linker keeps the first.
    objects, others = [], {}
    for name in (game.build / "link" / "objects.txt").read_text(encoding="utf-8").splitlines():
        if name not in replaced:
            copy = folder / "others" / name
            write_for_gnu(ObjectFile.read(game.build / "link" / name), copy)
            others[copy.name] = copy.as_posix()
        objects.append(replaced.get(name) or others[Path(name).name])
    runtime = OwnObject((folder / "runtime.o").as_posix(), "ARM9", {})
    run_gnu([GCC, *TARGET, "-c", (Path(__file__).parent / "runtime.s").as_posix(), "-o", runtime.path])

    names = {symbol.name for module in game.modules for symbol in read_symbols(module.symbols)}
    script = (game.build / "link" / "arm9.lcf").read_text(encoding="utf-8")
    script = translate(script, others, [*own, runtime], sorted(filter(re.compile("_Zn[wa]m").match, names)),
                       second_names(game.modules))
    (folder / "game.ld").write_text(script, encoding="utf-8", newline="\n")
    quoted = [f'"{path}"\n' for path in dict.fromkeys([*objects, runtime.path])]
    (folder / "objects.txt").write_text("".join(quoted), encoding="utf-8", newline="\n")
    run_gnu([LINKER, *FLAGS, "-T", (folder / "game.ld").as_posix(), f"@{(folder / 'objects.txt').as_posix()}",
             "-o", (folder / "game.elf").as_posix()])
    write_modules(folder / "build", game.modules, ObjectFile.read(folder / "game.elf"))
    shutil.copytree(game.build / "link" / "config", folder / "config", dirs_exist_ok=True)      # rom.py reads it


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
    result = subprocess.run(command, capture_output=True, text=True, errors="replace")
    if result.returncode:
        missing = sorted(set(re.findall(r"undefined reference to `(.+?)'", result.stderr)))
        raise UserError("The GCC build does not link: nothing defines\n  " + "\n  ".join(missing) if missing
                        else result.stderr.strip())


def write_modules(folder: Path, modules: list[Module], program: ObjectFile) -> None:
    contents = {section.name: section.data for section in program.sections}
    folder.mkdir(exist_ok=True)
    for module in modules:
        name = "ARM9" if module.name == "main" else module.name.upper()
        (folder / module.binary.name).write_bytes(contents[name])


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
