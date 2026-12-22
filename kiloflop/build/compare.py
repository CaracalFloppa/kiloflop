"""Step 6 of the build: compare every module with the ROM's, byte for byte, and say which functions differ."""
from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from pathlib import Path

from kiloflop.errors import UserError, run
from kiloflop.formats.dsd import DelinkedFile, DsdSymbol, Module, read_delinks, read_symbols
from kiloflop.formats.elf import ObjectFile
from kiloflop.game import Game

SHOWN = 10                              # how many differences to list for a module


@dataclass
class ModuleComparison:
    module: Module
    built: bytes
    original: bytes
    built_symbols: dict[str, dict[int, int]]        # name -> address -> size: private names can occur twice
    symbols: list[DsdSymbol]                        # what they should be
    files: list[DelinkedFile]
    start: int

    def differences(self) -> list[str]:
        """One entry a difference, the most telling kind only: a function of another size moves all that follows."""
        missing = [symbol for symbol in self.symbols if symbol.name not in self.built_symbols]
        if missing:
            return [f"{self.describe(symbol)}\n    is in symbols.txt, but the build has nothing of that name"
                    for symbol in missing]
        moved = [symbol for symbol in self.symbols if symbol.address not in self.built_symbols[symbol.name]]
        if not moved:
            return [f"{self.describe(symbol)}\n    has other contents, from 0x{address:08x}"
                    for symbol, address in self.changed()]
        resized = [symbol for symbol in self.symbols        # assembled functions have no size in the object
                   if symbol.is_function and symbol.size not in (sizes := self.built_symbols[symbol.name].values())
                   and any(sizes)]
        if resized:
            return [f"{self.describe(symbol)}\n    {symbol.size} bytes in the ROM, "
                    f"{min(self.built_symbols[symbol.name].values())} in yours" for symbol in resized]
        address = min(self.built_symbols[moved[0].name])
        return [f"{self.describe(moved[0])}\n    is at 0x{address:08x} in yours. What comes before it has another "
                "size, or another order"]

    def changed(self) -> list[tuple[DsdSymbol, int]]:
        """Each symbol with bytes of its own that differ, and the address of the first of them."""
        found = []
        symbols = [symbol for symbol in self.symbols if not symbol.is_label]
        for symbol, following in zip(symbols, [*symbols[1:], None], strict=True):
            first, end = symbol.address - self.start, following.address - self.start if following else len(self.built)
            built, original = self.built[first:end], self.original[first:end]
            if built != original:
                pairs = enumerate(zip(built, original, strict=False))
                found.append((symbol, symbol.address + next(index for index, pair in pairs if pair[0] != pair[1])))
        return found

    def describe(self, symbol: DsdSymbol) -> str:
        source = next((file.source for file in self.files for area in file.ranges
                       if area.start <= symbol.address < area.end), "a part of the ROM that has no source yet")
        return f"  {readable(symbol.name)}   {source}\n    0x{symbol.address:08x}  {symbol.name}"


def readable(name: str) -> str:
    """`Farm::next_day` for the compiler's `_ZN4Farm8next_dayEv`. Templates and operators stay as they are."""
    start = re.match(r"_Z(N?K?)(?=\d)", name)
    if not start:
        return name
    parts, position = [], start.end()
    while length := re.match(r"\d+", name[position:]):
        position += length.end()
        parts.append(name[position:position + int(length[0])])
        position += int(length[0])
        if not start[1]:
            break
    if start[1] and re.match(r"[CD]\d", name[position:]):
        parts.append(("~" if name[position] == "D" else "") + parts[-1])
    return "::".join(parts)


def original_binary(game: Game, module: Module) -> Path:
    if module.name in ("main", "itcm", "dtcm"):
        return game.extracted_rom / "arm9" / f"{'arm9' if module.name == 'main' else module.name}.bin"
    return game.extracted_rom / "arm9_overlays" / f"{module.name}.bin"


def compare(game: Game) -> list[str]:
    """A message for each module that differs."""
    program = ObjectFile.read(game.build / "link" / "game.elf")
    built_symbols: dict[str, dict[str, dict[int, int]]] = {}
    for symbol in program.symbols:
        if symbol.section and symbol.is_named:
            built_symbols.setdefault(symbol.section.name, {}).setdefault(symbol.name, {})[symbol.offset] = symbol.size

    messages = []
    for module in game.modules:
        built = (game.build / "link" / "build" / module.binary.name).read_bytes()
        sections, files = read_delinks(module.delinks)
        symbols = sorted(read_symbols(module.symbols), key=lambda symbol: symbol.address)
        section = "ARM9" if module.name == "main" else module.name.upper()
        comparison = ModuleComparison(module, built, original_binary(game, module).read_bytes(),
                                      built_symbols[section], symbols, files, min(area.start for area in sections))
        names_match = all(symbol.address in comparison.built_symbols.get(symbol.name, {}) for symbol in symbols)
        if comparison.built != comparison.original or not names_match:
            differences = comparison.differences()
            more = [f"  and {len(differences) - SHOWN} more"] if len(differences) > SHOWN else []
            messages.append("\n".join([f"{module.name} differs from the ROM:", *differences[:SHOWN], *more]))
    return messages


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("stamp", type=Path, help="a file to touch when everything matches")
    options = arguments.parse_args()
    messages = compare(Game.load(Path.cwd()))
    if messages:
        raise UserError("\n\n".join(messages))
    options.stamp.touch()


if __name__ == "__main__":
    run(main)
