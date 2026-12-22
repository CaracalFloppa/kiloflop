"""Is every name in symbols.txt at its address in the linked game? dsd compares the ARM9's. It doesn't know the ARM7."""
from __future__ import annotations

from kiloflop.checks import Report
from kiloflop.checks.tree import Tree, path_in
from kiloflop.errors import UserError
from kiloflop.formats.dsd import read_symbols
from kiloflop.formats.elf import ObjectFile
from kiloflop.tools import dsd_path, run_program


def check(tree: Tree) -> Report:
    link = tree.game.build / "link"
    try:
        run_program(dsd_path(tree.game.toolchain), "check", "symbols", "--fail", "--config-path",
                    link / "config" / "config.yaml", "--elf-path", link / "game.elf", "--max-lines", "20")
    except UserError as error:
        return Report(0, "", str(error).splitlines())
    problems = []
    count = sum(len(read_symbols(module.symbols)) for module in tree.game.modules)

    if tree.game.arm7 and (path := tree.game.arm7.symbols):
        tree.seen.add(path_in(tree.game, path))
        program = ObjectFile.read(tree.game.build / "arm7" / "arm7.elf")
        linked = {(symbol.name, symbol.offset) for symbol in program.symbols}
        symbols = read_symbols(path)
        count += len(symbols)
        problems += [f"{path_in(tree.game, path)}: {symbol.name} is not at 0x{symbol.address:08x} in the linked program"
                     for symbol in symbols                      # the address of a Thumb function is odd in the program
                     if linked.isdisjoint({(symbol.name, symbol.address), (symbol.name, symbol.address | 1)})]
    return Report(count, f"{count} names", problems)
