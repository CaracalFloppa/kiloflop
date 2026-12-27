"""Build one source by itself: for objdiff each time you save, and for `kiloflop diff`.

It takes the steps that ninja takes for that source: place, compile and fit. Then it makes the object as alike to the
original's as it can be: editor/alike.py. But ninja keeps a record of all it made, and two of them at once can damage
that record. This keeps none. It reads only what you wrote and what `kiloflop setup` got, and writes in a folder that no
step of the build uses. So it can run at any time, beside `ninja` and beside itself.

objdiff runs it as a program, in the way it would run `make`: with the path of the file it wants.

    build/objdiff/src/farm/chicken.o        the object of a source, as build/link/src/farm/chicken.o in the build
    build/context/src/farm/chicken.cpp      the headers of a source, for a scratch on decomp.me
"""
from __future__ import annotations

import argparse
import os
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from kiloflop.build.compile import compile_source
from kiloflop.build.fit import Fitter
from kiloflop.build.place import LinkedFile, linked_files, make_plans
from kiloflop.build.script import names_of_script
from kiloflop.editor.alike import Names, make_alike
from kiloflop.editor.context import write_context
from kiloflop.errors import UserError, run
from kiloflop.formats.dsd import read_symbols
from kiloflop.formats.elf import Binding, ObjectFile, write_object
from kiloflop.game import Game

OBJECTS, CONTEXTS = "build/objdiff", "build/context"


class OneSource:
    """A source, with all that its objects need from the game's config. `files` are the game's, as `linked_files` lists
    them, and `originals` is the folder with the objects that split.py cut from the ROM."""

    def __init__(self, game: Game, source: str, files: list[LinkedFile], originals: Path):
        self.game, self.source, self.originals = game, source, originals
        plans, self.names_elsewhere = make_plans(game, files, unfinished=source)
        self.plan = plans[source]
        self.addresses = defaultdict(set)
        for module in game.modules:
            for symbol in read_symbols(module.symbols):
                self.addresses[symbol.name].add((module.name, symbol.address))

    def compile(self, text: Path, target: Path) -> None:
        """Compile the source, or a file with another version of its text."""
        settings = self.game.compile_settings(self.source)
        flags = settings.flags
        if text != Path(self.source) and text.suffix != ".s":       # it can include headers that are beside the source
            flags = [*flags, "-i", Path(self.source).parent.as_posix()]
        compile_source(self.game.toolchain / "mwccarm" / settings.compiler, text, target, flags,
                       self.game.unpacked_rom.parent)

    def write(self, compiled: ObjectFile, folder: Path) -> None:
        """Make the objects of the compiled source in `folder`, each at the path that it has in build/link, to be
        compared with those in `originals`. Those of its entries that aren't `complete` are among them."""
        fitter = Fitter(self.source, compiled, self.plan, set(self.names_elsewhere))
        written = fitter.write(folder)
        objects = {path: ObjectFile.read(folder / path) for path in written}
        addresses = defaultdict(set, self.addresses)
        for path, object_file in objects.items():       # what fit.py had to make up a name for is in no symbols.txt
            place_of = dict(zip(object_file.sections, written[path], strict=True))
            for symbol in object_file.symbols:
                place = place_of.get(symbol.section)
                if (symbol.binding != Binding.LOCAL and place and place.address is not None
                        and symbol.name not in addresses):
                    addresses[symbol.name].add((place.range.module, place.address + symbol.offset))
        labels = {row.section: row.label for row in self.game.startup if row.source == self.source and row.label}
        for object_file in objects.values():            # script.py places these, and names them for the whole game
            for symbol in object_file.symbols:
                if symbol.section and symbol.section.name in labels:
                    addresses[symbol.name] = addresses[labels[symbol.section.name]]
        names = Names(addresses, names_of_script())
        for part in self.plan["objects"]:
            path = part["object"]
            if (self.originals / path).is_file():
                alike = make_alike(objects[path], written[path], ObjectFile.read(self.originals / path), part, names)
                write_object(folder / path, alike.sections, alike.symbols, alike.machine_flags)


def build_source(game: Game, source: str, folder: Path, originals: Path) -> None:
    """Make the objects of a source in `folder`. The current folder must be the game's, as for every step."""
    one = OneSource(game, source, linked_files(game.modules), originals)
    compiled = folder / f"{Path(source).name}.compiled.o"
    one.compile(Path(source), compiled)
    one.write(ObjectFile.read(compiled), folder)


def build_for_objdiff(game: Game, wanted: str) -> None:
    if wanted.startswith(f"{CONTEXTS}/"):
        source = wanted.removeprefix(f"{CONTEXTS}/")
        write_context(game, source, Path(wanted))
        return
    sources = {f"{OBJECTS}/{file.object_path}": file.entry.source for file in linked_files(game.modules)}
    if wanted not in sources:
        raise UserError(f"No source of the game makes {wanted}.", "Run `ninja`: it writes objdiff.json again.")
    target = Path(wanted)
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=game.build) as folder:
        build_source(game, sources[wanted], Path(folder), Path("build/link/delinks"))
        os.replace(Path(folder, target.relative_to(OBJECTS)), target)       # never half of a file, whoever reads it


def main() -> None:
    arguments = argparse.ArgumentParser(description="Build one file for objdiff.")
    arguments.add_argument("file", type=Path)
    build_for_objdiff(Game.load(Path.cwd()), arguments.parse_args().file.as_posix())


if __name__ == "__main__":
    run(main)
