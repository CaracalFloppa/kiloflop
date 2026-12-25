"""Which GCC this computer has. The answer is a file that the other steps read, so that they run again with a new one.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

from kiloflop.errors import run
from kiloflop.files import write_if_changed

GCC = "arm-none-eabi-g++"
LINKER = "arm-none-eabi-ld"
OLDEST = 15                             # the first that can be told to ignore errors in templates nobody uses


def missing_gcc(version_file: Path) -> str:
    """What is missing for the GCC build, or "" when there is a GCC that can do it."""
    return missing_for(version_file.read_text(encoding="utf-8"))


def missing_version() -> str:
    """The same, for a program that asks GCC itself."""
    return missing_for(installed_version())


def missing_for(version: str) -> str:
    if not version:
        return f"needs {GCC} {OLDEST} or later, and there is none"
    if int(version.split(".")[0]) < OLDEST:
        return f"needs {GCC} {OLDEST} or later, and this one is {version}"
    return ""


def installed_version() -> str:
    if not shutil.which(GCC) or not shutil.which(LINKER):
        return ""
    return subprocess.run([GCC, "-dumpfullversion"], capture_output=True, text=True).stdout.strip()


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("version_file", type=Path)
    write_if_changed(arguments.parse_args().version_file, installed_version())


if __name__ == "__main__":
    run(main)
