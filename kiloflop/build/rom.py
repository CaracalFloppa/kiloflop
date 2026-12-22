"""The last step: pack the modules, the ARM7 program and the original's files into a ROM, `build/<game>.nds`.

dsd does the packing. A changed game packs just as well as one that matches: this step does not depend on the
comparison.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from kiloflop.errors import run
from kiloflop.game import Game
from kiloflop.tools import dsd_path, run_dsd

# Two checksums in the header. The first is of the start of the program as the cartridge sends it, encrypted, which
# takes keys from the console to compute. dsd writes 0 there, and the second one is of the header with that in it.
CHECKSUMS = ((0x6C, 0x6E), (0x15E, 0x160))


def same_but_for_checksums(built: bytes, original: bytes) -> bool:
    start = 0
    for first, end in CHECKSUMS:
        if built[start:first] != original[start:first]:
            return False
        start = end
    return built[start:] == original[start:]


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("rom", type=Path)
    rom = arguments.parse_args().rom
    game = Game.load(Path.cwd())
    dsd = dsd_path(game.toolchain)
    link = game.build / "link"
    run_dsd(dsd, "rom", "config", "--elf", link / "game.elf", "--config", link / "config" / "config.yaml")
    config = link / "build" / "rom_config.yaml"
    if game.arm7:
        text = re.sub(r"^arm7_bin: .*$", "arm7_bin: ../../arm7/arm7.bin", config.read_text(encoding="utf-8"),
                      flags=re.M)
        config.write_text(text, encoding="utf-8", newline="\n")
    run_dsd(dsd, "rom", "build", "--config", config, "--rom", rom)
    if same_but_for_checksums(rom.read_bytes(), game.read_rom()):
        print(f"{rom} is the original game, byte for byte (only the header's checksums are not filled in).")
    else:
        print(f"{rom} differs from the original game.")


if __name__ == "__main__":
    run(main)
