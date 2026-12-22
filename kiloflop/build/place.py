"""Step 1 of the build: decide where every source file's code and data go.

dsd's config says which addresses belong to each source, and what is at each address. This step turns that into one
small plan per source, `build/plan/<source>.json`, and rewrites a plan only when it changes. Editing a line of
`symbols.txt` therefore rebuilds the one object it is about. This is the plan of a small one:

    {
      "keep_new": true,                     keep functions that symbols.txt doesn't name yet
      "startup_sections": [],               what the SDK wants next to its start-up code: see script.py
      "objects": [{                         one for each entry in delinks.txt
        "object": "src/farm/chicken.o",
        "module": "ov002",
        "ranges": [{"kind": ".text",        what the compiler calls such a section
                    "linked_as": ".text",   what the linker script calls it: .rodata may be .rodata.first there
                    "start": 35205080, "end": 35205228}],
        "symbols": [[35205080, "_ZN7Chicken3layEv", "global"], ...]
      }]
    }

It also writes the copy of dsd's config that the link reads, in `build/link/config/`. The linker tells objects apart
by file name alone, so in that copy no two files share a name.
"""
from __future__ import annotations

import json
import os
import re
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from operator import attrgetter
from pathlib import Path, PurePosixPath

from kiloflop.errors import run
from kiloflop.files import write_if_changed
from kiloflop.formats.dsd import AUTOMATIC_NAME, DelinkedFile, Module, Range, read_delinks, read_symbols
from kiloflop.game import Game

# The compiler puts data meant for the DTCM (the CPU's fast data memory) in sections of its own.
DTCM_SECTIONS = {".data": ".dtcm", ".bss": ".dtcm.bss"}


@dataclass(frozen=True)
class LinkedFile:
    """One entry of a module's delinks.txt, and the path it is linked under."""
    module: Module
    entry: DelinkedFile
    link_path: str

    @property
    def object_path(self) -> str:
        """Where its object goes, inside build/link."""
        return PurePosixPath(self.link_path).with_suffix(".o").as_posix()


def linked_files(modules: list[Module]) -> list[LinkedFile]:
    """Every file of the game. A file whose name is taken gets its module's added: `util.c`, then `util@ov008.c`.

    Names that differ only in upper and lower case count as the same, as they do for a Windows program.
    """
    taken, files = set(), []
    for module in modules:
        for entry in read_delinks(module.delinks)[1]:
            path = PurePosixPath(entry.path)
            name, copies = path.stem, 1
            while path.stem.lower() in taken:
                number = f"-{copies}" if copies > 1 else ""
                path = path.with_name(f"{name}@{module.name}{number}{path.suffix}")
                copies += 1
            taken.add(path.stem.lower())
            files.append(LinkedFile(module, entry, path.as_posix()))
    return files


def own_sources(game: Game, files: list[LinkedFile]) -> list[str]:
    """The sources that are built and are the game's own, not a library's."""
    return sorted({file.entry.source for file in files if file.entry.complete and game.is_own_code(file.entry.source)})


def make_plans(game: Game, files: list[LinkedFile], unfinished: str = "") -> tuple[dict[str, dict], list[str]]:
    """The plan of every source that is built, and the names that a source may define although the game's copy is
    another. The plan of the source `unfinished` also has its entries that aren't `complete`, to compare them."""
    address_of = attrgetter("address")
    symbols = {module.name: sorted(read_symbols(module.symbols), key=address_of) for module in game.modules}
    startup = defaultdict(list)
    for row in game.startup:
        startup[row.source].append(row.section)

    objects, placed = defaultdict(list), set()
    for file in files:
        if file.entry.complete or file.entry.source == unfinished:
            rows = symbols[file.module.name]
            contents = [symbol for area in file.entry.ranges
                        for symbol in rows[bisect_left(rows, area.start, key=address_of):
                                           bisect_left(rows, area.end, key=address_of)]]
            placed.update(contents)
            objects[file.entry.source].append({
                "object": file.object_path,
                "module": file.module.name,
                "ranges": [range_entry(file.module, area) for area in file.entry.ranges],
                "symbols": [[symbol.address, symbol.name, "label" if symbol.is_label else symbol.scope]
                            for symbol in contents],
            })
    # What a source adds to the game is kept, but not while it has a function that doesn't match yet. The game has the
    # ROM's copy of that one, and so nothing uses what was added for it.
    begun = {file.entry.source for file in files if not file.entry.complete}
    plans = {source: {"keep_new": source not in begun and not game.compile_settings(source).drop_unused,
                      "startup_sections": startup[source],
                      "objects": parts} for source, parts in objects.items()}

    # A name can have a copy in another source, and then it is `weak`. Or its copy is in no source yet, but in the part
    # cut from the ROM. dsd's own names for things there (func_02001234) don't count: no source defines one of those,
    # and without them names_elsewhere.json doesn't change each time a source claims some of that part.
    elsewhere = {symbol.name for rows in symbols.values() for symbol in rows
                 if symbol.scope == "weak" or (symbol not in placed and not AUTOMATIC_NAME.fullmatch(symbol.name))}
    return plans, sorted(elsewhere)


def range_entry(module: Module, area: Range) -> dict:
    """A range, with the name the compiler gives such a section and the name the linker script knows it by."""
    kind = "." + area.section.split(".")[1]             # a module may split .rodata into .rodata.first, .rodata.second
    if module.name == "dtcm":
        kind = DTCM_SECTIONS[kind]
    return {"kind": kind, "linked_as": area.section, "start": area.start, "end": area.end}


def write_link_config(game: Game, files: list[LinkedFile], folder: Path) -> None:
    """Copy dsd's config into `folder`, with each file's `link_path` and with all output beside that folder."""
    link_paths = {(file.module.name, file.entry.path): file.link_path for file in files}
    for module in game.modules:
        lines = module.delinks.read_text(encoding="utf-8").splitlines()
        lines = [f"{link_paths[module.name, line.rstrip()[:-1]]}:" if line[:1].strip() else line for line in lines]
        write_if_changed(folder / f"{module.name}.delinks.txt", "\n".join(lines) + "\n")

    module_name = ""

    def new_value(line: re.Match) -> str:
        nonlocal module_name
        before, key, value = line.groups()
        if key == "name":
            module_name = value
        elif key == "build_path":
            value = ".."
        elif key == "delinks_path":
            value = "../delinks"
        elif key == "object":
            value = f"../build/{PurePosixPath(value).name}"
        elif key == "delinks":
            value = f"{module_name}.delinks.txt"
        else:
            value = Path(os.path.relpath(game.dsd_config.parent / value, folder)).as_posix()
        return f"{before}{key}: {value}"

    keys = "name|rom_config|build_path|delinks_path|object|delinks|symbols|relocations"
    config = re.sub(rf"^([\s-]*)({keys}): (\S+)$", new_value, game.dsd_config.read_text(encoding="utf-8"), flags=re.M)
    write_if_changed(folder / "config.yaml", config)


def main() -> None:
    game = Game.load(Path.cwd())
    files = linked_files(game.modules)
    plans, names_elsewhere = make_plans(game, files)
    for source, plan in plans.items():
        write_if_changed(game.build / "plan" / f"{source}.json", json.dumps(plan, indent=1))
    write_if_changed(game.build / "plan" / "names_elsewhere.json", json.dumps(names_elsewhere, indent=0))
    write_link_config(game, files, game.build / "link" / "config")


if __name__ == "__main__":
    run(main)
