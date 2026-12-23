"""Step 4 of the build: cut the parts of the ROM that no source claims yet into objects. The link needs all of the game.

dsd does the work. It also cuts out the original of every source, which is what objdiff compares ours with. dsd puts all
functions of one into one section. A call counts from 8 bytes further on, so one to the next function has an address
inside the caller, and objdiff takes it for a jump within it. So here each function gets a section of its own, as the
compiler writes them.
"""
from __future__ import annotations

import argparse
import shutil
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path

from kiloflop.errors import run
from kiloflop.formats.elf import SHF_EXECUTE, ObjectFile, Relocation, Section, Symbol, SymbolKind, write_object
from kiloflop.tools import run_program

GAP = "_dsd_gap@"                       # how dsd names the objects of what no source claims


def cut(dsd: Path, config: Path) -> None:
    """Write the objects into the folder `delinks` beside the config's."""
    run_program(dsd, "delink", "--all-mapping-symbols", "--config-path", config)


def functions_apart(object_file: ObjectFile) -> ObjectFile:
    """The same object, with a section for each function that starts at a multiple of 4, as every section does."""
    sections, pieces = [], {}
    for section in object_file.sections:
        starts = sorted({0} | {symbol.offset for symbol in object_file.symbols
                               if symbol.section is section and symbol.kind == SymbolKind.FUNCTION and symbol.size
                               and symbol.offset % 4 == 0 and section.flags & SHF_EXECUTE})
        parts = [Section(section.name, section.type, section.flags, end - start, section.alignment if start == 0 else 4,
                         section.data[start:end], [Relocation(each.offset - start, each.type, each.symbol, each.addend)
                                                   for each in section.relocations if start <= each.offset < end])
                 for start, end in zip(starts, [*starts[1:], section.size], strict=True)]
        pieces[section] = starts, parts
        sections += parts
    marks: dict[Section, dict[int, Symbol]] = defaultdict(dict)         # `$a` and the like, which hold until the next
    for symbol in object_file.symbols:
        if symbol.section and symbol.is_mapping:
            marks[symbol.section][symbol.offset] = symbol
    new_marks = []
    for section, (starts, parts) in pieces.items():
        for start, part in zip(starts, parts, strict=True):
            before = max((offset for offset in marks[section] if offset <= start), default=start)
            if before < start:
                mark = marks[section][before]
                new_marks.append(Symbol(mark.name, part, 0, 0, mark.kind, mark.binding))
    for symbol in object_file.symbols:
        if symbol.section:
            starts, parts = pieces[symbol.section]
            index = bisect_right(starts, symbol.offset) - 1
            symbol.section, symbol.offset = parts[index], symbol.offset - starts[index]
    return ObjectFile(object_file.machine_flags, sections, [*object_file.symbols, *new_marks])


def put_functions_apart(path: Path) -> None:
    original = functions_apart(ObjectFile.read(path))
    write_object(path, original.sections, original.symbols, original.machine_flags)


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("dsd", type=Path)
    arguments.add_argument("config", type=Path)
    arguments.add_argument("stamp", type=Path, help="a file to touch when this is done")
    options = arguments.parse_args()
    # dsd writes every object again, in the folder build/link/delinks beside delinks.stamp. Those of a source that has
    # been renamed or deleted would stay, so all go first.
    shutil.rmtree(options.stamp.with_suffix(""), ignore_errors=True)
    cut(options.dsd, options.config)
    for path in options.stamp.with_suffix("").rglob("*.o"):
        if not path.name.startswith(GAP):
            put_functions_apart(path)
    options.stamp.touch()


if __name__ == "__main__":
    run(main)
