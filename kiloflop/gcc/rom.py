"""Pack the GCC build into a ROM, or say why there is none."""
from __future__ import annotations

import argparse
from pathlib import Path

from kiloflop.build.rom import pack
from kiloflop.errors import UserError, run
from kiloflop.game import Game
from kiloflop.gcc.version import missing_gcc


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("rom", type=Path)
    rom = arguments.parse_args().rom
    game = Game.load(Path.cwd())
    folder = game.build / "gcc"
    if missing := missing_gcc(folder / "version.txt"):
        raise UserError(f"The GCC build {missing}.", "Arm's website and most Linux distributions have it.")
    if errors := (folder / "errors.txt").read_text(encoding="utf-8"):
        raise UserError(errors)
    pack(game, folder, rom)


if __name__ == "__main__":
    run(main)
