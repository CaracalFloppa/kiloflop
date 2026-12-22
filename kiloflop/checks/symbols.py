"""Is every name in symbols.txt at its address in the linked game? dsd compares them."""
from __future__ import annotations

from kiloflop.checks import Report
from kiloflop.checks.tree import Tree
from kiloflop.errors import UserError
from kiloflop.formats.dsd import read_symbols
from kiloflop.tools import dsd_path, run_program


def check(tree: Tree) -> Report:
    link = tree.game.build / "link"
    try:
        run_program(dsd_path(tree.game.toolchain), "check", "symbols", "--fail", "--config-path",
                    link / "config" / "config.yaml", "--elf-path", link / "game.elf", "--max-lines", "20")
    except UserError as error:
        return Report(0, "", str(error).splitlines())
    count = sum(len(read_symbols(module.symbols)) for module in tree.game.modules)
    return Report(count, f"{count} names")
