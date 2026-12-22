"""Would clang-format change anything? The game's `.clang-format` says how its code is laid out."""
from __future__ import annotations

import re
import subprocess
from concurrent.futures import ThreadPoolExecutor

import clang_format

from kiloflop.checks import Report, Skipped
from kiloflop.checks.tree import Tree

FILES_AT_ONCE = 40


def check(tree: Tree) -> Report:
    if not tree.files(".clang-format"):
        raise Skipped("the game has no .clang-format")
    program = clang_format.get_executable("clang-format")
    files = tree.own_code()

    def changes(some: list[str]) -> str:
        result = subprocess.run([program, "--dry-run", *some], cwd=tree.game.root, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
        return result.stderr

    with ThreadPoolExecutor() as pool:
        output = "".join(pool.map(changes, [files[start:start + FILES_AT_ONCE]
                                            for start in range(0, len(files), FILES_AT_ONCE)]))
    lines = {}                                          # the first line it would change in each file
    for path, line in re.findall(r"^(.+?):(\d+):\d+: \w+: ", output, re.M):
        lines.setdefault(path, line)
    if output and not lines:
        return Report("", [output])                     # .clang-format itself is wrong
    return Report(f"{len(files)} files", [f"{path}:{line}: run `clang-format -i {path}`"
                                          for path, line in sorted(lines.items())])
