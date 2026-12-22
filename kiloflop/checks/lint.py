"""Does clang-tidy find anything? The game's `.clang-tidy` lists what it looks for.

clang-tidy takes a few seconds for some sources, so ninja runs it on each source by itself. That is `main` here, which
writes what it finds to `build/lint/<source>.txt`. `check` collects these files.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import subprocess
from pathlib import Path

import clang_tidy

from kiloflop.build.compile import write_header_list
from kiloflop.checks import Report, Skipped
from kiloflop.checks.tree import Tree
from kiloflop.errors import run
from kiloflop.files import write_if_changed
from kiloflop.gcc.compile import language_flags

CLANG_ONLY = ["--target=armv5te-none-eabi", "-mcpu=arm946e-s", "-mfloat-abi=soft", "-w",
              "-H"]                     # list the headers it reads, for ninja
# The language of 2003 with the few later things that the headers' translation needs, and no complaints about
# templates that nobody uses.
CLANG_ONLY_CPP = ["-std=gnu++11", "-fdelayed-template-parsing"]

UNEXPLAINED = re.compile(r"\bNOLINT(?!END)\w*(?:\([^)]*\))?(?!:\s*\S)(?![\w(])")     # clang-tidy itself wants none


def clang_flags(source: str, flags: list[str]) -> list[str]:
    return [*language_flags(source, flags), *CLANG_ONLY, *([] if source.endswith(".c") else CLANG_ONLY_CPP)]


def check(tree: Tree) -> Report:
    if not tree.files(".clang-tidy"):
        raise Skipped("the game has no .clang-tidy")
    results = [path for source in tree.own_code() if (path := tree.game.build / "lint" / f"{source}.txt").is_file()]
    findings = {f"{path}:{number}: give the reason after this NOLINT, as in `// NOLINT(rule): the reason`"
                for path in tree.own_code() for number, line in enumerate(tree.read(path).split("\n"), 1)
                if UNEXPLAINED.search(line)}
    findings |= {finding for path in results for finding in path.read_text(encoding="utf-8").splitlines()}
    own = {finding for finding in findings if tree.game.is_own_code(finding.split(":")[0])}

    def place(finding: str) -> tuple[str, int]:
        path, line, _ = finding.split(":", 2)
        return path, int(line)

    return Report(len(results), f"{len(results)} sources", sorted(own, key=place))


def main() -> None:
    arguments = argparse.ArgumentParser(description="Run clang-tidy on one source.")
    arguments.add_argument("source", type=Path)
    arguments.add_argument("findings", type=Path)
    arguments.add_argument("--flags", type=Path, help="a file with clang's flags")
    options = arguments.parse_args()
    flags = shlex.split(options.flags.read_text(encoding="utf-8"))
    result = subprocess.run([clang_tidy.get_executable("clang-tidy"), "--quiet", "--header-filter=.*", options.source,
                             "--", *flags], capture_output=True, text=True, encoding="utf-8", errors="replace")
    found = re.findall(r"^(\S.*?):(\d+):\d+: (?:warning|error): (.*)$", result.stdout, re.M)
    if result.returncode and not found:
        found = [(options.source.as_posix(), 1, " ".join((result.stderr or result.stdout).split()))]
    lines = {f"{from_here(path)}:{line}: {message}" for path, line, message in found}
    write_if_changed(options.findings, "".join(f"{line}\n" for line in sorted(lines)))

    headers = {from_here(path) for path in re.findall(r"^\.+ (.+)$", result.stderr, re.M)}
    missing = re.findall(r"'(.+?)' file not found", result.stdout)      # ninja runs this again until they are there
    write_header_list(options.findings.with_suffix(".d"), options.findings, sorted(headers) + missing)


def from_here(path: str) -> str:
    return Path(os.path.relpath(path)).as_posix()


if __name__ == "__main__":
    run(main)
