"""Cut the parts of the ROM that no source claims yet into objects, so that the link has the whole game.

dsd does the work. It also cuts out the original of every source that is finished, which is what objdiff compares
ours with.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("dsd", type=Path)
    arguments.add_argument("config", type=Path)
    arguments.add_argument("stamp", type=Path, help="a file to touch when this is done")
    options = arguments.parse_args()
    shutil.rmtree(options.stamp.with_suffix(""), ignore_errors=True)    # objects of sources that have a new name
    subprocess.run([options.dsd, "delink", "--all-mapping-symbols", "--config-path", options.config], check=True)
    options.stamp.touch()


if __name__ == "__main__":
    main()
