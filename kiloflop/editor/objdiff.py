"""Write `objdiff.json`, the project file of objdiff (https://github.com/encounter/objdiff).

objdiff shows two objects side by side: the original of a source, which split.py cut out of the ROM, and yours as fit.py
wrote it. With this file it knows both for every source. It also knows how to build yours again as soon as you save it:
with build/one_source.py, and not with ninja, which you may be running yourself at that moment.

`ninja progress` lets objdiff count what matches in the game that ninja built. So that count has a project file of its
own, `build/progress/objdiff.json`, with the objects in build/link. A further version of the game has only this one.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from functools import cache
from pathlib import Path

from kiloflop.build.one_source import CONTEXTS, OBJECTS
from kiloflop.build.place import LinkedFile, linked_files
from kiloflop.errors import run
from kiloflop.files import write_if_changed
from kiloflop.formats.dsd import DsdSymbol, read_symbols
from kiloflop.formats.elf import ObjectFile, is_numbered
from kiloflop.game import CompileSettings, Game, load_for_step
from kiloflop.tools import dsd_path, run_metrowerks, run_program

CATEGORIES = {"game": "Game code", "library": "Library code"}


def project(game: Game, objects: str, root: str = "") -> dict:
    """The project file for a folder from which `root` leads to the game's. Your side is in the folder `objects`."""
    files = {f"{link_folder(game)}/delinks/{file.object_path}": file for file in linked_files(game.modules)}
    symbols = {module.name: read_symbols(module.symbols) for module in game.modules}
    numbered = {module: [symbol for symbol in found if is_numbered(symbol.name)] for module, found in symbols.items()}
    addresses = {module: {symbol.name: symbol.address for symbol in found} for module, found in symbols.items()}
    units = [unit(game, file, objects, numbered[file.module.name]) for file in files.values()]
    for gap in originals(game):
        if gap["target_path"] not in files:
            gap["metadata"]["progress_categories"] = category_of_gap(game, gap, list(files.values()), addresses)
            units.append(gap)
    for each in units:
        each |= {key: root + each[key] for key in ("target_path", "base_path") if key in each}
    return {
        "$schema": "https://raw.githubusercontent.com/encounter/objdiff/main/config.schema.json",
        "custom_make": Path(sys.executable).as_posix(),
        "custom_args": ["-m", "kiloflop.build.one_source"],
        "build_target": False,
        "build_base": True,
        "progress_categories": [{"id": key, "name": name} for key, name in CATEGORIES.items()],
        # The compiler gives each string a section of its own, and the original has one for all. objdiff's report joins
        # such sections unless told otherwise, and then finds no pair for some.
        "options": {"combineDataSections": False, "combineTextSections": False},
        "units": units,
    }


def link_folder(game: Game) -> str:
    return (game.build / "link").relative_to(game.root).as_posix()


def originals(game: Game) -> list[dict]:
    """Every object that dsd cuts out of the ROM, those of code without a source included."""
    config = f"{link_folder(game)}/config/config.yaml"
    units = json.loads(run_program(dsd_path(game.toolchain), "objdiff", "--config-path", config, "--stdout",
                                   folder=game.root))["units"]
    return [{"name": row["name"], "target_path": Path(game.root / row["target_path"]).resolve()
             .relative_to(game.root).as_posix(), "metadata": {"auto_generated": True}} for row in units]


def category_of_gap(game: Game, gap: dict, files: list[LinkedFile], addresses: dict[str, dict[str, int]]) -> list[str]:
    """Whose code it is that no source has yet. The linker puts a library's files side by side, so what is between two
    of them is the library's too. Anything else counts as the game's own. The few bytes that the linker leaves free
    between two files are nobody's: nothing in the ROM has a name there."""
    module = gap["name"].partition("@")[2].rpartition("_")[0]           # _dsd_gap@ov001_12
    address = min((addresses[module][symbol.name] for symbol in ObjectFile.read(game.root / gap["target_path"]).symbols
                   if symbol.section and symbol.section.name != ".bss" and symbol.name in addresses[module]),
                  default=None)
    if address is None:
        return []
    ranges = [(area.start, file.entry.source) for file in files if file.module.name == module
              for area in file.entry.ranges]
    before = max((each for each in ranges if each[0] < address), default=None)
    after = min((each for each in ranges if each[0] > address), default=None)
    is_library = before and after and not any(game.is_own_code(source) for _, source in (before, after))
    return ["library" if is_library else "game"]


def unit(game: Game, file: LinkedFile, objects: str, numbered: list[DsdSymbol]) -> dict:
    source = file.entry.source
    result = {
        "name": file.link_path,
        "target_path": f"{link_folder(game)}/delinks/{file.object_path}",
        "metadata": {"source_path": source, "complete": file.entry.complete,
                     "progress_categories": ["game" if game.is_own_code(source) else "library"]},
    }
    # ninja builds only what is complete, for the game. one_source.py also builds a source that somebody has begun.
    if not file.entry.complete and (objects != OBJECTS or not (game.root / source).is_file()):
        return result
    result["base_path"] = f"{objects}/{file.object_path}"
    if not source.endswith(".s"):
        result["scratch"] = scratch(game, source, game.compile_settings(source))
    # objdiff takes names such as @1234 for ones that the compiler made up anew, and guesses which belong together.
    # Here fit.py has given both sides the same ones.
    names = [symbol.name for symbol in numbered
             if any(area.start <= symbol.address < area.end for area in file.entry.ranges)]
    if names:
        result["symbol_mappings"] = {name: name for name in names}
    return result


def scratch(game: Game, source: str, settings: CompileSettings) -> dict:
    """What objdiff's decomp.me button sends along. The context has the headers in it, so no flag names a file."""
    flags = [flag for before, flag in zip(["", *settings.flags], settings.flags, strict=False)
             if not {before, flag} & {"-i", "-ir", "-include"}]
    return {"platform": "nds_arm9", "compiler": decomp_me_compiler(game.toolchain / "mwccarm" / settings.compiler),
            "c_flags": shlex.join(flags), "ctx_path": f"{CONTEXTS}/{source}", "build_ctx": True}


@cache
def decomp_me_compiler(folder: Path) -> str:
    """decomp.me's name for a compiler: `mwcc_30_131` for one that says it is "Version 3.0 build 131"."""
    major, minor, build = re.search(r"Version (\d+)\.(\d+) build (\d+)",
                                    run_metrowerks(folder / "mwccarm.exe", ["-version"])).groups()
    return f"mwcc_{major}{minor}_{build}"


def main() -> None:
    game, _ = load_for_step(argparse.ArgumentParser(description="Write the project files of objdiff."))
    progress = game.build / "progress"
    to_the_top = Path(os.path.relpath(game.root, progress)).as_posix()
    projects = {progress / "objdiff.json": project(game, link_folder(game), f"{to_the_top}/")}
    if not game.version:
        projects[game.root / "objdiff.json"] = project(game, OBJECTS)
    for path, contents in projects.items():
        write_if_changed(path, json.dumps(contents, indent=1) + "\n")


if __name__ == "__main__":
    run(main)
