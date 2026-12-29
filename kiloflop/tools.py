"""How Kiloflop runs the programs in a game's `toolchain/` folder: dsd, objdiff, and the original compiler and linker.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from kiloflop.errors import UserError

# The Metrowerks programs warn when these are not set.
METROWERKS_VARIABLES = {"MWCIncludes": ".", "MWLibraries": "."}
LONG_PATH = 150                         # a folder's, that may leave too little for the files in it


def program_path(toolchain: Path, name: str) -> Path:
    return toolchain / (f"{name}.exe" if os.name == "nt" else name)


def dsd_path(toolchain: Path) -> Path:
    return program_path(toolchain, "dsd")


def run_program(program: Path, *arguments: str | Path, folder: Path | None = None) -> str:
    """Run dsd or objdiff, and return what it printed as its result."""
    words = [str(argument) for argument in arguments]
    try:
        return run([installed(program)], words, folder)[0]
    except UserError as error:
        if not re.search(r"^ +0: ", str(error), re.M):
            raise
        log = program.parent.with_name("build") / f"{program.stem}.log"
        log.parent.mkdir(exist_ok=True)
        log.write_text(f"{error}\n", encoding="utf-8")
        reason = re.search(r"^Error: (.*?):?$", str(error), re.M)
        raise UserError(f"`{program.stem} {words[0]} {words[1]}` failed: {reason[1] if reason else 'it crashed.'}",
                        f"All that it printed is in {log}.") from None


def write_object_list(path: Path, objects: list[str]) -> None:
    """Write a list of files for the original linker, which takes a space as the end of a name."""
    lines = [f'"{name}"\n' if " " in name else f"{name}\n" for name in objects]
    path.write_text("".join(lines), encoding="utf-8", newline="\n")


def run_metrowerks(program: Path, arguments: list[str], folder: Path | None = None) -> str:
    """Run the compiler, assembler or linker, and return all it printed."""
    try:
        return "".join(run([installed(each) for each in metrowerks_command(program)], arguments, folder)).strip()
    except UserError as error:
        longest = max([str(folder or Path.cwd()), *arguments], key=len)
        if len(longest) < LONG_PATH:
            raise
        raise UserError(f"{error}\n", f"The cause may be this path of {len(longest)} characters:\n{longest}\n"
                        f"{program.name} can't open a file whose whole path has more than 259. If so, build in a "
                        "folder with a shorter one.") from None


def metrowerks_command(program: Path) -> list[Path]:
    """These are Windows programs. On other systems wibo runs them: a small program that does the part of Windows they
    need."""
    if os.name == "nt":
        return [program]
    return [program.parents[3] / "wibo", program]       # the program is toolchain/mwccarm/2.0/sp1p5/mwccarm.exe


def run_checker(command: list[str | Path], folder: Path | None = None) -> subprocess.CompletedProcess:
    """Run GCC, GNU ld or one of clang's tools for a step that writes down what they find. If one was stopped, as Linux
    does when the memory is full, that says nothing about the game. So the step ends here, and ninja runs it again."""
    result = subprocess.run(command, cwd=folder, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode < 0 or "signal terminated program" in result.stderr:       # the second is GCC about its parts
        sys.exit(f"{Path(command[0]).name} was stopped before it was done. Is the memory full? Try it again.")
    return result


def installed(program: Path) -> Path:
    if not program.is_file():
        raise UserError(f"{program} does not exist.", "Run `kiloflop setup` to get it.")
    return program


def run(programs: list[Path], arguments: list[str], folder: Path | None) -> tuple[str, str]:
    """Run a program with its arguments. Returns what it wrote to its standard output and to its standard error."""
    result = subprocess.run([*programs, *arguments], cwd=folder, env={**os.environ, **METROWERKS_VARIABLES},
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        output = (result.stdout + result.stderr).strip()
        if missing := re.search(r"version `GLIBC_([\d.]+)' not found", output):
            raise UserError(f"This Linux is too old for {programs[-1].name}, which needs glibc {missing[1]}.",
                            "Ubuntu 24.04, Debian 13 and Fedora 40 have it, and so does anything later.")
        raise UserError(output or f"{programs[-1].name} failed without a message (exit code {result.returncode}).")
    return result.stdout, result.stderr
