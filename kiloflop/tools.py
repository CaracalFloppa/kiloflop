"""How Kiloflop runs the programs in a game's `toolchain/` folder: dsd, objdiff, and the original compiler and linker.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from kiloflop.errors import UserError

# The Metrowerks programs warn when these are not set.
METROWERKS_VARIABLES = {"MWCIncludes": ".", "MWLibraries": "."}


def program_path(toolchain: Path, name: str) -> Path:
    return toolchain / (f"{name}.exe" if os.name == "nt" else name)


def dsd_path(toolchain: Path) -> Path:
    return program_path(toolchain, "dsd")


def run_program(program: Path, *arguments: str | Path, folder: Path | None = None) -> str:
    """Run dsd or objdiff, and return what it printed as its result."""
    return run([installed(program)], [str(argument) for argument in arguments], folder)[0]


def run_metrowerks(program: Path, arguments: list[str], folder: Path | None = None) -> str:
    """Run the compiler, assembler or linker, and return all it printed."""
    return "".join(run([installed(each) for each in metrowerks_command(program)], arguments, folder)).strip()


def metrowerks_command(program: Path) -> list[Path]:
    """These are Windows programs. On other systems wibo runs them: a small program that does the part of Windows they
    need."""
    if os.name == "nt":
        return [program]
    return [program.parents[3] / "wibo", program]       # the program is toolchain/mwccarm/2.0/sp1p5/mwccarm.exe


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
