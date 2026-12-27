"""One function, compiled from any text of its source, beside the ROM's.

This works before the game's config knows that the source has the function: neither delinks.txt nor symbols.txt has to
be changed to compare the two. What is needed is made in a folder that goes away again, as for `kiloflop diff`.
"""
from __future__ import annotations

import contextlib
import io
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from kiloflop.build.compare import readable
from kiloflop.build.one_source import OneSource
from kiloflop.build.place import linked_files, write_link_config
from kiloflop.build.split import cut, functions_apart
from kiloflop.diff import function_pairs
from kiloflop.errors import UserError
from kiloflop.formats.dsd import Module
from kiloflop.formats.elf import ObjectFile, Symbol, SymbolKind, write_object
from kiloflop.matching.layout import Layout
from kiloflop.matching.rom import Function, Rom
from kiloflop.matching.tables import Finder
from kiloflop.tools import dsd_path, program_path, run_program


@dataclass(frozen=True)
class Wanted:
    """The ROM's function, and what the source calls it."""
    function: Function
    name: str

    @classmethod
    def parse(cls, rom: Rom, text: str, source: str = "") -> Wanted:
        """`Chicken::lay`, or `Chicken::lay=0x0218d204` while the ROM's function has no name yet."""
        typed = re.fullmatch(r"(.+)=([\w:]+)", text)            # `Egg::operator==` has no address behind its last sign
        function = rom.find(typed[2] if typed else text, source)
        return cls(function, typed[1] if typed else function.name)


class Trial:
    """Everything that stays the same from one text to the next. `folder` is a temporary one, and the current folder has
    to be the game's."""

    def __init__(self, rom: Rom, source: str, wanted: Wanted, folder: Path):
        self.game, self.source, self.wanted, self.folder = rom.game, source, wanted, folder
        function = wanted.function
        if function.source not in (None, source):
            raise UserError(f"{function.name} is in {function.source}, and not in {source}.")
        files = linked_files(self.modules(rom) if function.is_open else self.game.modules)
        write_link_config(self.game, files, folder / "config")
        self.object_path = next(
            file.object_path for file in files if file.entry.source == source and file.module.name == function.module
            and any(area.start <= function.address < area.end for area in file.entry.ranges))
        cut(dsd_path(self.game.toolchain), folder / "config" / "config.yaml")
        self.originals = folder / "delinks"
        original = functions_apart(ObjectFile.read(self.originals / self.object_path))
        write_object(self.originals / self.object_path, original.sections, original.symbols, original.machine_flags)
        write_alone(original, function.symbol, folder / "original.o")
        self.one = OneSource(self.game, source, files, self.originals)
        self.compiled_name = function.symbol                        # the compiler's name for it, after the first `pair`

    def modules(self, rom: Rom) -> list[Module]:
        """The game's, but the function's has a delinks.txt in which the source has the function and its data. Without
        the data, no table or text that only this source has would get the name that the ROM's has. It joins what the
        source has already, because the compiler can write all constants of a file as one piece."""
        function = self.wanted.function
        module = rom.modules[function.module]
        layout = Layout(module.delinks.read_text(encoding="utf-8"))
        layout.begin(self.source, rom.section_name(function.place), function.address, function.end)
        for area in Finder(rom).find([function]).free_ranges(rom, function.module):
            layout.add(self.source, area.section, area.start, area.end)
        delinks = self.folder / "delinks.txt"
        delinks.write_text(layout.text, encoding="utf-8")
        return [replace(each, delinks=delinks) if each == module else each for each in rom.modules.values()]

    def pair(self, text: str | None = None) -> tuple[dict, dict]:
        """The ROM's function and yours, as objdiff compares them. Without a text it is the source as it is."""
        with TemporaryDirectory(dir=self.folder) as name:
            folder = Path(name)
            path = Path(self.source)
            if text is not None:
                path = folder / path.name                   # the compiler puts the file's name into some symbols
                path.write_text(text, encoding="utf-8", newline="\n")
            self.compile(path, folder / "compiled.o")
            yours = ObjectFile.read(folder / "compiled.o")
            symbol, function = self.wanted.function.symbol, self.your_function(yours)
            self.compiled_name, function.name = function.name, symbol
            self.one.write(yours, folder)
            write_alone(ObjectFile.read(folder / self.object_path), symbol, folder / "yours.o")
            result = json.loads(run_program(program_path(self.game.toolchain, "objdiff-cli"), "diff",
                                            "-1", self.folder / "original.o", "-2", folder / "yours.o",
                                            "--format", "json", "--output", "-"))
        return next((original, yours) for original, yours in function_pairs(result) if original and yours)

    def compile(self, text: Path, compiled: Path) -> None:
        """Without the warnings: they are about the source, and `ninja` shows them."""
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.one.compile(text, compiled)
        except UserError as error:
            raise UserError(f"{self.source} doesn't compile:", errors_of(str(error), text, self.source)) from None

    def your_function(self, yours: ObjectFile) -> Symbol:
        """The function in the compiled object, by the game's name for it or else by its name in the source."""
        function, name = self.wanted.function, self.wanted.name
        defined = [symbol for symbol in yours.symbols if symbol.section and symbol.kind == SymbolKind.FUNCTION
                   and symbol.is_named]
        named = ([symbol for symbol in defined if symbol.name == function.symbol]
                 or [symbol for symbol in defined if name in (symbol.name, readable(symbol.name))])
        if len(named) == 1:
            return named[0]
        if named:
            raise UserError(f"{self.source} has {len(named)} functions with the name {name}. Give the one you mean by "
                            "its symbol:", "\n".join(f"  {symbol.name}={function.typed}" for symbol in named))
        new = list(dict.fromkeys(readable(symbol.name) for symbol in defined
                                 if symbol.name not in self.one.addresses))
        listed = "\nThe game's config doesn't know these in it:\n  " + "\n  ".join(new) if new else ""
        raise UserError(f"{self.source} makes no function {name}.{listed}",
                        f"Say which one is meant: {new[0] if len(new) == 1 else 'Chicken::lay'}={function.typed}")


def errors_of(output: str, text: Path, source: str) -> str:
    """What the compiler says about a source, without the warnings, and with the source's name for a copy of it. An
    error has no word that would tell it from the rest, so what isn't known to be a warning stays."""
    for name in (text.as_posix(), text.as_posix().replace("/", "\\")):
        output = output.replace(name, source)
    return "\n".join(line for line in output.splitlines() if not re.search(r":\d+: warning: ", line))


def write_alone(whole: ObjectFile, name: str, path: Path) -> None:
    """An object with this function and nothing else, so that nothing else has to be compared."""
    function = next((symbol for symbol in whole.symbols if symbol.name == name and symbol.section), None)
    if function is None:
        raise UserError(f"The source's object has no {readable(name)} at its place.",
                        "Is it `static` and unused, or is it another copy of an inline function?")
    section = function.section
    alone = replace(section, relocations=[])
    copies = {symbol: replace(symbol, section=alone) for symbol in whole.symbols if symbol.section is section}
    copies |= {each.symbol: Symbol(each.symbol.name) for each in section.relocations if each.symbol not in copies}
    alone.relocations = [replace(each, symbol=copies[each.symbol]) for each in section.relocations]
    write_object(path, [alone], list(copies.values()), whole.machine_flags)
