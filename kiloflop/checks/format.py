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

    def changes(some: list[str]) -> subprocess.CompletedProcess:
        return subprocess.run([program, "--dry-run", *some], cwd=tree.game.root, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")

    with ThreadPoolExecutor() as pool:
        results = list(pool.map(changes, [files[start:start + FILES_AT_ONCE]
                                          for start in range(0, len(files), FILES_AT_ONCE)]))
    output = "".join(result.stderr for result in results)
    lines = {}                                          # the first line it would change in each file
    for path, line in re.findall(r"^(.+?):(\d+):\d+: \w+: ", output, re.M):
        lines.setdefault(path, line)
    if not lines and (output or any(result.returncode for result in results)):
        return Report(0, "", [output or "clang-format stopped without a message"])      # .clang-format may be wrong
    return Report(len(files), f"{len(files)} files", [f"{path}:{line}: run `clang-format -i {path}`"
                                          for path, line in sorted(lines.items())])
