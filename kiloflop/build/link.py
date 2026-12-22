"""Step 6 of the build: join all objects into the game's modules.

The original linker writes each module to `build/link/build/` and the whole program to `build/link/game.elf`. Its map,
`game.elf.xMAP`, lists everything in it with the object that each came from, and what was left out.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from kiloflop.errors import UserError, run
from kiloflop.game import Game
from kiloflop.tools import run_metrowerks


def explain(output: str) -> str:
    """The linker's errors, with what to do about the most common one."""
    output = "\n".join(line for line in output.splitlines() if ": warning:" not in line)
    missing = sorted(set(re.findall(r"Undefined : \"(.+?)\"", output)))
    if missing:
        output += ("\n\nNo file defines " + ", ".join(missing) + ".\nIf you renamed one, use the same name in the "
                   "source and in symbols.txt.")
    return output


def main() -> None:
    argparse.ArgumentParser(description="Link the game.").parse_args()
    game = Game.load(Path.cwd())
    try:
        run_metrowerks(game.toolchain / "mwccarm" / game.linker / "mwldarm.exe",
                       [*game.link_flags, "-map", "closure,unused", "@objects.txt", "arm9.lcf", "-o", "game.elf"],
                       game.build / "link")
    except UserError as failure:
        raise UserError(explain(str(failure))) from None


if __name__ == "__main__":
    run(main)
