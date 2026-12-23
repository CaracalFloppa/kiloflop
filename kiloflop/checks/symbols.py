"""Is every name in symbols.txt at its address in the linked game, and does every line of relocs.txt say what the ROM
does?

dsd compares the names of the ARM9. It doesn't know the ARM7. The build takes the lines of relocs.txt from dsd's files
only for code without a source, so a wrong one could go unnoticed: here each is compared with the bytes it is about.
"""
from __future__ import annotations

import struct

from kiloflop.build.compare import original_binary
from kiloflop.checks import Report, Skipped
from kiloflop.checks.tree import Tree, path_in
from kiloflop.errors import UserError
from kiloflop.formats.dsd import Module, Reference, read_delinks, read_references, read_symbols
from kiloflop.formats.elf import ObjectFile
from kiloflop.tools import dsd_path, run_program


def check(tree: Tree) -> Report:
    link = tree.game.build / "link"
    if any((link / "build" / module.binary.name).stat().st_size != original_binary(tree.game, module).stat().st_size
           for module in tree.game.modules):
        raise Skipped("the modules differ in size, so most names have moved. See `modules`")
    try:
        run_program(dsd_path(tree.game.toolchain), "check", "symbols", "--fail", "--config-path",
                    link / "config" / "config.yaml", "--elf-path", link / "game.elf", "--max-lines", "20")
    except UserError as error:
        return Report(0, "", str(error).splitlines())
    problems = [problem for module in tree.game.modules for problem in wrong_references(tree, module)]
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
    return Report(count, f"{count} names, and every reference", problems)


def wrong_references(tree: Tree, module: Module) -> list[str]:
    game = tree.game
    original = original_binary(game, module).read_bytes()
    start = min(area.start for area in read_delinks(module.delinks)[0])
    path = path_in(game, module.relocations)
    tree.seen.add(path)
    problems = []
    for reference in read_references(module.relocations):
        place = reference.address - start
        if not 0 <= place <= len(original) - 4:
            problems.append(f"{path}: 0x{reference.address:08x} is not in {module.name}")
        elif (target := target_in_rom(reference, original[place:place + 4])) != reference.target:
            problems.append(f"{path}: 0x{reference.address:08x} leads to 0x{target:08x} in the ROM, and not to "
                            f"0x{reference.target:08x}")
    return problems


def target_in_rom(reference: Reference, contents: bytes) -> int:
    """Where these four bytes lead: an address, or an instruction with the distance to one."""
    if reference.kind == "load":
        target = int.from_bytes(contents, "little")
        return target - 1 if target == reference.target + 1 else target     # the address of Thumb code is odd
    if reference.kind.startswith("arm"):
        word = int.from_bytes(contents, "little")
        half = word >> 23 & 2 if reference.kind == "arm_call_thumb" else 0
        return reference.address + 8 + signed(word, 24) * 4 + half
    first, second = struct.unpack("<HH", contents)                          # a call in Thumb code takes two halves
    target = reference.address + 4 + signed(first << 11 | second & 0x7FF, 22) * 2
    return target & ~3 if reference.kind == "thumb_call_arm" else target


def signed(value: int, bits: int) -> int:
    """The lowest `bits` bits, as a number that can be negative."""
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >> (bits - 1) else value
