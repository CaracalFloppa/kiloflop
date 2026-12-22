"""How Kiloflop runs the programs in a game's `toolchain/` folder: dsd, and the original compiler and linker."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from kiloflop.errors import UserError

# The Metrowerks programs warn when these are not set.
METROWERKS_VARIABLES = {"MWCIncludes": ".", "MWLibraries": "."}


def run_metrowerks(program: Path, arguments: list[str], folder: Path | None = None) -> str:
    """Run the compiler, assembler or linker, and return what it printed. They are Windows programs. On other systems
    wibo runs them: a small program that does the part of Windows they need."""
    if os.name == "nt":
        return run([installed(program)], arguments, folder)
    wibo = program.parents[3] / "wibo"                  # the program is toolchain/mwccarm/2.0/sp1p5/mwccarm.exe
    return run([installed(wibo), installed(program)], arguments, folder)


def run_dsd(dsd: Path, *arguments: str | Path) -> str:
    return run([installed(dsd)], [str(argument) for argument in arguments])


def dsd_path(toolchain: Path) -> Path:
    return toolchain / ("dsd.exe" if os.name == "nt" else "dsd")


def installed(program: Path) -> Path:
    if not program.is_file():
        raise UserError(f"{program} does not exist.", "docs/build.md says what belongs in toolchain/.")
    return program


def run(programs: list[Path], arguments: list[str], folder: Path | None = None) -> str:
    result = subprocess.run([*programs, *arguments], cwd=folder, env={**os.environ, **METROWERKS_VARIABLES},
                            capture_output=True, text=True, errors="replace")
    output = (result.stdout + result.stderr).strip()
    if result.returncode:
        raise UserError(output or f"{programs[-1].name} failed without a message (exit code {result.returncode}).")
    return output
