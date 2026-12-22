"""The last step: pack the modules, the ARM7 program and the original's files into a ROM, `build/<game>.nds`.

dsd does the packing. A changed game packs just as well as one that matches: this step does not depend on the
comparison.
"""
from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

from kiloflop.game import Game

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
    dsd = game.toolchain / "dsd"
    link = game.build / "link"
    subprocess.run([dsd, "rom", "config", "--elf", link / "game.elf", "--config", link / "config" / "config.yaml"],
                   check=True)
    config = link / "build" / "rom_config.yaml"
    if game.arm7:
        text = re.sub(r"^arm7_bin: .*$", "arm7_bin: ../../arm7/arm7.bin", config.read_text(encoding="utf-8"),
                      flags=re.M)
        config.write_text(text, encoding="utf-8", newline="\n")
    subprocess.run([dsd, "rom", "build", "--config", config, "--rom", rom], check=True)
    if same_but_for_checksums(rom.read_bytes(), game.rom.read_bytes()):
        print(f"{rom} is the original game, byte for byte (only the header's checksums are not filled in).")
    else:
        print(f"{rom} differs from the original game.")


if __name__ == "__main__":
    main()
