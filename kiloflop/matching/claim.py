"""`kiloflop match claim SOURCE FUNCTION...`: write into the game's config that a source has these functions.

Each function is compared first. Those that match go into the source's entries in delinks.txt, together with the tables
and texts that they read, and from then on the build takes them from the source. One that doesn't match gets an entry
without `complete`: `kiloflop diff` and objdiff show it, and the build still has the ROM's copy.

symbols.txt gets the names that the compiler gives the functions, and a name where each range of data starts and ends.
It keeps none inside a table: relocs.txt has the table and the distance instead. That is how dsd wants it.

At the end the whole source is compared. If something in it doesn't match with the new config, the old one comes back.
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import signal
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from kiloflop.build.place import linked_files, write_link_config
from kiloflop.build.split import cut
from kiloflop.checks import Skipped
from kiloflop.checks.tree import SOURCES, Tree
from kiloflop.diff import compare, matches, summary
from kiloflop.errors import UserError
from kiloflop.files import write_if_changed
from kiloflop.formats.dsd import AUTOMATIC_NAME, DsdSymbol, Module, read_symbols
from kiloflop.game import Game
from kiloflop.matching.attempts import prepared
from kiloflop.matching.layout import Layout
from kiloflop.matching.rom import Function, Rom
from kiloflop.matching.score import score
from kiloflop.matching.tables import Finder, Table
from kiloflop.matching.trial import Wanted
from kiloflop.tools import dsd_path


@dataclass
class Claim:
    """What the config is going to say."""
    rom: Rom
    source: str
    module: Module
    names: dict[int, str] = field(default_factory=dict)     # what the compiler calls each function, by its address
    matching: list[Function] = field(default_factory=list)
    begun: list[Function] = field(default_factory=list)

    def texts(self, with_data: bool, texts_first: bool = False) -> dict[Path, str]:
        """The new text of each file that changes."""
        layout = Layout(self.module.delinks.read_text(encoding="utf-8"), self.rom.vtables(self.module.name))
        for function in self.begun:
            layout.begin(self.source, self.rom.section_name(function.place), function.address, function.end)
        for function in self.matching:
            layout.add(self.source, self.rom.section_name(function.place), function.address, function.end)
        places, tables = [], []
        if with_data:
            tables = self.data.tables
            for area in self.data.free_ranges(self.rom, self.module.name, self.source):
                layout.add(self.source, area.section, area.start, area.end, texts_first)
                places += [area.start, area.end]
        return {self.module.delinks: layout.text, **renamed(self.rom, self.module, self.names, places, tables)}

    def find_data(self) -> None:
        self.data = Finder(self.rom).find(sorted(self.matching, key=lambda function: function.address))


def claim(game: Game, source: Path, functions: list[str]) -> None:
    name = game.path_inside(source)
    if not (game.root / name).is_file():
        raise UserError(f"There is no {name}.")
    rom = Rom(game)
    wanted = list({each.function.place: each for each in (Wanted.parse(rom, text) for text in functions)}.values())
    if len({each.function.module for each in wanted}) > 1:
        raise UserError("These functions are in several modules.", "Claim those of each module by themselves.")
    new = Claim(rom, name, rom.modules[wanted[0].function.module])
    for each in wanted:
        if not each.function.is_open:
            raise UserError(f"{each.function.source} has {each.function.name} already.")
        with prepared(rom, name, each) as trial:
            result = score(*trial.pair())
            new.names[each.function.address] = trial.compiled_name
        (new.begun if result.total else new.matching).append(each.function)
        print(f"{each.name}: {result}")
    before = read_symbols(new.module.symbols)
    if new.matching:
        new.find_data()
        write_what_matches(game, new)
        print("The build has what matches from the source now. Run `ninja`: it compares the whole game.")
    else:
        with written(new.texts(with_data=False)) as keep:
            keep()
        print(f"`kiloflop diff {name}` and objdiff show it now, and the build keeps the ROM's copy.")
    warn_of_old_names(game, new.module, before)


def write_what_matches(game: Game, new: Claim) -> None:
    """Try the ways in which the data can belong to the source, the usual one first, until all of it matches."""
    areas = new.data.free_ranges(new.rom, new.module.name, new.source)
    ways = [{"with_data": True}, {"with_data": True, "texts_first": True}] if areas else []
    problem = ""
    for way in (*ways, {"with_data": False}):
        texts = new.texts(**way)
        with written(texts) as keep:
            found = compared(game, new.source)
            if found is None:
                keep()
        if found is None:
            if way["with_data"]:
                print("\n".join(f"  with 0x{area.start:08x} to 0x{area.end:08x} in {area.section}" for area in areas))
            elif areas:
                print("Its data stays the ROM's, because the source doesn't define it.")
            return
        problem = problem or found
    raise UserError("Nothing is claimed, because the source as a whole would not match then:", problem)


def compared(game: Game, source: str) -> str | None:
    """What differs in the entries of the source that are `complete`."""
    os.chdir(game.root)
    files = linked_files(game.modules)
    paths = [file.object_path for file in files if file.entry.source == source and file.entry.complete]
    with TemporaryDirectory(dir=game.build) as folder:
        write_link_config(game, files, Path(folder, "config"))
        cut(dsd_path(game.toolchain), Path(folder, "config", "config.yaml"))
        with contextlib.redirect_stdout(io.StringIO()):         # the compiler's warnings, which `ninja` shows
            pairs, data = compare(game, source, paths, Path(folder))
    return None if matches(pairs, data) else summary(source, pairs, data)


@contextlib.contextmanager
def written(texts: dict[Path, str]) -> Iterator[Callable[[], None]]:
    """The config with these texts. Afterwards the old one comes back, also after Ctrl-C or an error, unless what this
    gives was called."""
    before, kept = {path: path.read_bytes() for path in texts}, []
    try:
        for path, text in texts.items():
            write_if_changed(path, text)
        yield lambda: kept.append(True)
    finally:
        if not kept:
            with uninterrupted():
                for path, contents in before.items():
                    write_if_changed(path, contents)


@contextlib.contextmanager
def uninterrupted() -> Iterator[None]:
    """A second Ctrl-C has to wait."""
    usual = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, usual)


def renamed(rom: Rom, module: Module, functions: dict[int, str], places: list[int], tables: list[Table]
            ) -> dict[Path, str]:
    """symbols.txt and each relocs.txt in line with what is claimed. `places` are where its data starts and ends."""
    ends = {area.end for area in rom.sections[module.name]}
    known = {address for place, address in rom.names if place == module.name}
    inside = {address: table.start for table in tables for address in range(table.start + 1, table.end)
              if places and min(places) <= table.start < max(places)}
    lines = []
    for line in module.symbols.read_text(encoding="utf-8").splitlines():
        address = int(found[1], 16) if (found := re.search(r" addr:0x([0-9a-fA-F]+)", line)) else None
        if " kind:function" in line and address in functions:
            line = functions[address] + line[line.index(" "):]
        if not (" kind:data" in line and address in inside):
            lines.append(line)
    for place in sorted(set(places) - ends - known):
        at = next((index for index, line in enumerate(lines)
                   if (found := re.search(r" kind:(?:data|bss)\S* addr:0x([0-9a-fA-F]+)", line))
                   and int(found[1], 16) > place), len(lines))
        prefix = "" if module.name in ("main", "itcm", "dtcm") else f"{module.name}_"
        lines.insert(at, f"data_{prefix}{place:08x} kind:data(any) addr:0x{place:08x}")

    def from_table(line: re.Match[str]) -> str:
        target = int(line[1], 16)
        if target not in inside:
            return line[0]
        return f" to:0x{inside[target]:08x} add:{target - inside[target] + int(line[2] or '0', 0):#x} module:{line[3]}"

    number = re.fullmatch(r"ov(\d+)", module.name)
    here = re.escape(f"overlay({int(number[1])})" if number else module.name)
    pattern = re.compile(rf" to:0x([0-9a-fA-F]+)(?: add:(-?0x[0-9a-fA-F]+))? module:({here})(?=\s)")
    return {module.symbols: "\n".join([*lines, ""]),
            **{other.relocations: pattern.sub(from_table, other.relocations.read_text(encoding="utf-8"))
               for other in rom.modules.values()}}


def warn_of_old_names(game: Game, module: Module, before: list[DsdSymbol]) -> None:
    """Sources that still have a name that symbols.txt no longer has would not link."""
    now = {symbol.name for symbol in read_symbols(module.symbols)}
    gone = [symbol.name for symbol in before if symbol.name not in now
            and (not symbol.is_function or AUTOMATIC_NAME.fullmatch(symbol.name))]
    if not gone:
        return
    word, tree = re.compile(rf"\b(?:{'|'.join(map(re.escape, gone))})\b"), Tree(game)
    try:
        users = {path: found[0] for path in tree.files("*") if path.endswith(SOURCES)
                 and (found := word.search(tree.read(path)))}
    except Skipped:                                         # the game isn't in git
        return
    if users:
        print("These names are no longer in symbols.txt, but still in sources:\n"
              + "\n".join(f"  {name}   {path}" for path, name in users.items()))
