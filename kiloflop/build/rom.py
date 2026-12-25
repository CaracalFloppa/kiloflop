"""The last step: pack the modules, the ARM7 program and the original's files into a ROM, `build/<game>.nds`.

dsd does the packing. A changed game packs just as well as one that matches: this step does not depend on the
comparison.
"""
from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

from kiloflop.errors import run
from kiloflop.game import Game
from kiloflop.tools import dsd_path, run_program

# The start of the program, which a cartridge sends encrypted, and the two checksums in the ROM's header.
SECURE_AREA = slice(0x4000, 0x8000)
SECURE_AREA_CHECKSUM = slice(0x6C, 0x6E)
HEADER_CHECKSUM = slice(0x15E, 0x160)


def fill_in_checksums(rom: bytearray, original: bytes) -> bool:
    """Write the header's checksums, or return False if that isn't possible.

    The first one is of the secure area in its encrypted form, and encrypting takes keys from the console. dsd leaves
    it 0. While the secure area is the original's, so is its checksum.
    """
    if rom[SECURE_AREA] != original[SECURE_AREA]:
        return False
    rom[SECURE_AREA_CHECKSUM] = original[SECURE_AREA_CHECKSUM]
    rom[HEADER_CHECKSUM] = crc16(rom[:HEADER_CHECKSUM.start]).to_bytes(2, "little")
    return True


def crc16(contents: bytes) -> int:
    """The CRC-16 the DS uses: polynomial 0x8005 with the bits in reverse order, starting from 0xFFFF."""
    checksum = 0xFFFF
    for byte in contents:
        checksum ^= byte
        for _ in range(8):
            checksum = checksum >> 1 ^ (0xA001 if checksum & 1 else 0)
    return checksum


def pack(game: Game, link: Path, rom: Path) -> bool:
    """Pack what was linked in the folder `link`. Returns False when the header's checksums can't be made."""
    write_rom_config(game, link, game.build / "arm7" / "arm7.bin")
    return write_rom(game, link, rom)


def write_rom_config(game: Game, link: Path, arm7: Path) -> None:
    """Have dsd list what goes into the ROM, in the folder's build/rom_config.yaml. `arm7` is our own program for the
    second CPU. Without an [arm7] table in the game's settings, the original's is used."""
    run_program(dsd_path(game.toolchain), "rom", "config", "--elf", link / "game.elf", "--config",
                link / "config" / "config.yaml")
    if game.arm7:
        config = link / "build" / "rom_config.yaml"
        path = Path(os.path.relpath(arm7, config.parent)).as_posix()
        text = re.sub(r"^arm7_bin: .*$", f"arm7_bin: {path}", config.read_text(encoding="utf-8"), flags=re.M)
        config.write_text(text, encoding="utf-8", newline="\n")


def write_rom(game: Game, link: Path, rom: Path) -> bool:
    run_program(dsd_path(game.toolchain), "rom", "build", "--config", link / "build" / "rom_config.yaml", "--rom", rom)
    contents = bytearray(rom.read_bytes())
    has_checksums = fill_in_checksums(contents, game.read_rom())
    rom.write_bytes(contents)
    return has_checksums


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("rom", type=Path)
    rom = arguments.parse_args().rom
    game = Game.load(Path.cwd())
    has_checksums = pack(game, game.build / "link", rom)
    if rom.read_bytes() == game.read_rom():
        print(f"{rom} is the original game, byte for byte.")
    elif has_checksums:
        print(f"{rom} differs from the original game.")
    else:
        print(f"{rom} differs from the original game. The change reaches into the first 16 KB of the program. "
              "The header has a checksum of those that takes the console's keys to calculate, so it is 0 here.")


if __name__ == "__main__":
    run(main)
