"""Step 4 of the build: cut the parts of the ROM that no source claims yet into objects. The link needs all of the game.

dsd does the work. It also cuts out the original of every source that is finished, which is what objdiff compares
ours with.
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from kiloflop.errors import run
from kiloflop.tools import run_program


def cut(dsd: Path, config: Path) -> None:
    run_program(dsd, "delink", "--all-mapping-symbols", "--config-path", config)


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("dsd", type=Path)
    arguments.add_argument("config", type=Path)
    arguments.add_argument("stamp", type=Path, help="a file to touch when this is done")
    options = arguments.parse_args()
    # dsd writes every object again, in the folder build/link/delinks beside delinks.stamp. Those of a source that has
    # been renamed or deleted would stay, so all go first.
    shutil.rmtree(options.stamp.with_suffix(""), ignore_errors=True)
    cut(options.dsd, options.config)
    options.stamp.touch()


if __name__ == "__main__":
    run(main)
