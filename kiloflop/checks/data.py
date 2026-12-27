"""Does every data file of the game that can be decoded build back to the same bytes?

The formats are the game's own: `data_formats` in its config names a Python package with these in it. docs/data.md has
the smallest one:

    round_trip(path, data)      decode a file down to its last part, build it again, and return the bytes. It raises
                                ValueError if no format is for this file, or if it can't be decoded
    layout_problems()           a list of what the formats have wrong about the structs in the game's headers
    READS                       patterns for the files of the repository that the formats take names or structs from
"""
from __future__ import annotations

import importlib
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

from kiloflop.checks import Report, Skipped
from kiloflop.checks.tree import Tree, path_in


def check(tree: Tree) -> Report:
    package = tree.game.checks.data_formats
    if not package:
        raise Skipped("the game has no formats for its data")
    folder = tree.configured("data_formats")
    files = tree.game.unpacked_rom / "files"
    paths = sorted(path.relative_to(files).as_posix() for path in files.rglob("*") if path.is_file())
    formats = load(package)
    tree.files(f"{folder}/*.py", *formats.READS)
    tree.seen.add(path_in(tree.game, tree.game.unpacked_rom / "config.yaml"))
    problems = formats.layout_problems()
    # The largest files first: then no process is left with one of them at the end.
    paths.sort(key=lambda path: -(files / path).stat().st_size)
    with ProcessPoolExecutor(min(os.cpu_count() or 1, 8)) as pool:
        problems += sorted(filter(None, pool.map(partial(problem_with, package, files), paths, chunksize=8)))
    return Report(len(paths), f"{len(paths)} files", problems)


def load(package: Path):
    sys.dont_write_bytecode = True      # a check leaves nothing in the game's folders
    if str(package.parent) not in sys.path:
        sys.path.insert(0, str(package.parent))
    return importlib.import_module(package.name)


def problem_with(package: Path, files: Path, path: str) -> str:
    data = (files / path).read_bytes()
    try:
        built = load(package).round_trip(path, data)
    except ValueError as error:
        return f"{path}: {error}"
    return "" if built == data else f"{path}: decoded and built again, it is not the same file"
