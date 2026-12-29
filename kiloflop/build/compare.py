"""Step 7 of the build: compare every module and the ARM7 program with the ROM's, byte for byte, and say which functions
differ."""
from __future__ import annotations

import argparse
import re
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

from kiloflop.build.arm7 import read_layout
from kiloflop.errors import UserError, run
from kiloflop.formats.dsd import DelinkedFile, DsdSymbol, Module, read_delinks, read_symbols
from kiloflop.formats.elf import ObjectFile, is_numbered
from kiloflop.game import GAME_FILE, Game, load_for_step

SHOWN = 10                              # how many differences to list for a module


@dataclass(frozen=True)
class Difference:
    symbol: DsdSymbol | None            # None when it is about the module as a whole
    text: str
    to_diff: bool = False               # whether `kiloflop diff` has something to show about the symbol


@dataclass(eq=False)
class ModuleComparison:
    module: Module
    built: bytes
    original: bytes
    built_symbols: dict[str, dict[int, int]]        # name -> address -> size: private names can occur twice
    symbols: list[DsdSymbol]                        # what they should be
    files: list[DelinkedFile]
    start: int

    def layout_differences(self) -> list[Difference]:
        """What is missing or in the wrong place. The most telling kind only: a function of another size moves all
        that follows it."""
        present = [symbol for symbol in self.symbols if symbol.name in self.built_symbols]
        missing = [symbol for symbol in self.symbols
                   if symbol.name not in self.built_symbols and not is_numbered(symbol.name)]
        if missing:
            return [Difference(symbol, "is in symbols.txt, but the build has nothing of that name")
                    for symbol in missing]
        resized = []
        for symbol in present:
            sizes = self.built_symbols[symbol.name].values()
            if symbol.is_function and symbol.size and any(sizes) and symbol.size not in sizes:
                resized.append(symbol)              # an assembled function has no size in its object
        if resized:
            return [Difference(symbol, f"{symbol.size} bytes in the ROM, "
                                       f"{min(self.built_symbols[symbol.name].values())} in yours", to_diff=True)
                    for symbol in resized]
        moved = next((symbol for symbol in present if symbol.address not in self.built_symbols[symbol.name]), None)
        if moved is None or self.moved_as_a_whole():
            return []
        address = min(self.built_symbols[moved.name])
        unknown = self.unknown_between(moved.address, address)
        reason = (f"Before it comes {', '.join(map(readable, unknown))}, which symbols.txt doesn't have" if unknown else
                  "What comes before it has another size, or another order")
        return [Difference(moved, f"is at 0x{address:08x} in yours. {reason}")]

    def unknown_between(self, start: int, end: int) -> list[str]:
        """What the build has between two addresses and the game does not: a function you added, most likely."""
        known = {symbol.name for symbol in self.symbols}
        return [name for name, places in self.built_symbols.items() if name not in known
                and any(size and start <= address < end for address, size in places.items())]

    def moved_as_a_whole(self) -> bool:
        """Whether nothing is wrong with the module but that another one before it in memory grew or shrank."""
        distances = [{address - symbol.address for address in self.built_symbols[symbol.name]}
                     for symbol in self.symbols if symbol.name in self.built_symbols]
        return bool(distances and set.intersection(*distances) - {0})

    def content_differences(self) -> list[Difference]:
        if self.built == self.original:
            return []
        found = [Difference(symbol, f"has other contents, from 0x{address:08x}", to_diff=True)
                 for symbol, address in self.changed()]
        return found or [Difference(None, f"It has {len(self.built)} bytes, and the ROM's has {len(self.original)}.")]

    def changed(self) -> list[tuple[DsdSymbol, int]]:
        """Each symbol with bytes of its own that differ, and the address of the first of them."""
        different = [self.start + offset for offset, pair in enumerate(zip(self.built, self.original, strict=False))
                     if pair[0] != pair[1]]
        symbols = [symbol for symbol in self.symbols if not symbol.is_label]
        addresses = [symbol.address for symbol in symbols]
        found = {}
        for address in different:
            symbol = symbols[max(bisect_right(addresses, address) - 1, 0)]
            found.setdefault(symbol, address)
        return list(found.items())

    def source_of(self, symbol: DsdSymbol) -> str | None:
        return next((file.source for file in self.files if file.complete for area in file.ranges
                     if area.start <= symbol.address < area.end), None)

    def describe(self, difference: Difference) -> str:
        symbol = difference.symbol
        if symbol is None:
            return f"  {difference.text}"
        source = self.source_of(symbol) or "a part of the ROM that has no source yet"
        return (f"  {readable(symbol.name)}   {source}\n    0x{symbol.address:08x}  {symbol.name}\n"
                f"    {difference.text}")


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
        return game.unpacked_rom / "arm9" / f"{'arm9' if module.name == 'main' else module.name}.bin"
    return game.unpacked_rom / "arm9_overlays" / f"{module.name}.bin"


def load(game: Game) -> list[ModuleComparison]:
    program = ObjectFile.read(game.build / "link" / "game.elf")
    built_symbols: dict[str, dict[str, dict[int, int]]] = {}
    for symbol in program.symbols:
        if symbol.section and symbol.is_named and symbol.offset:        # what is missing is at 0
            built_symbols.setdefault(symbol.section.name, {}).setdefault(symbol.name, {})[symbol.offset] = symbol.size

    comparisons = []
    for module in game.modules:
        sections, files = read_delinks(module.delinks)
        comparisons.append(ModuleComparison(
            module, (game.build / "link" / "build" / module.binary.name).read_bytes(),
            original_binary(game, module).read_bytes(),
            built_symbols.get("ARM9" if module.name == "main" else module.name.upper(), {}),
            sorted(read_symbols(module.symbols), key=lambda symbol: symbol.address), files,
            min(area.start for area in sections)))
    return comparisons


def report(comparisons: list[ModuleComparison]) -> str:
    """What to look at first. One thing out of place changes every address that points past it, in all modules, so
    differences in contents only mean something once the layout is right."""
    differences = {comparison: found for comparison in comparisons if (found := comparison.layout_differences())}
    advice = ["Other differences are not shown: they can come from this one."]
    if not differences:
        differences = {comparison: found for comparison in comparisons if (found := comparison.content_differences())}
        advice = []
    messages, commands = [], []
    for comparison, found in differences.items():
        more = [f"  and {len(found) - SHOWN} more"] if len(found) > SHOWN else []
        messages.append("\n".join([f"{comparison.module.name} differs from the ROM:",
                                   *map(comparison.describe, found[:SHOWN]), *more]))
        commands += [f"See it: kiloflop diff {source} {readable(difference.symbol.name)}" for difference in found
                     if difference.to_diff and difference.symbol.is_function
                     and (source := comparison.source_of(difference.symbol))]
    return "\n\n".join([*messages, *advice, *commands[:1]])


def arm7_difference(game: Game) -> str:
    if not game.arm7:
        return ""
    built, original = (path.read_bytes() for path in (game.build / "arm7" / "arm7.bin", game.original_arm7))
    if built == original:
        return ""
    advice = ("\nThe linker leaves out what only a gap calls, unless a `keep` line there names it."
              if read_layout(game.arm7.layout).gaps else "")
    return (f"The ARM7 program differs from the ROM's: {len(built)} bytes, not {len(original)}, and the first "
            f"difference is at offset 0x{first_difference(built, original):x}.\nIts source is Nintendo's, so check the "
            f"[arm7] flags in {GAME_FILE} and {game.arm7.layout.relative_to(game.root).as_posix()}.{advice}")


def first_difference(built: bytes, original: bytes) -> int:
    pairs = enumerate(zip(built, original, strict=False))
    return next((index for index, (ours, theirs) in pairs if ours != theirs), min(len(built), len(original)))


def differences(game: Game) -> str:
    """Everything that is not as in the ROM, as text for the user, or "" when the game matches."""
    return "\n\n".join(filter(None, [report(load(game)), arm7_difference(game)]))


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("stamp", type=Path, help="a file to touch when everything matches")
    game, options = load_for_step(arguments)
    if found := differences(game):
        raise UserError(found)
    options.stamp.touch()


if __name__ == "__main__":
    run(main)
