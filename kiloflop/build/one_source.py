"""Build one source by itself: for objdiff each time you save, and for `kiloflop diff`.

It takes the steps that ninja takes for that source: place, compile and fit. But ninja keeps a record of all it made,
and two of them at once can damage that record. This keeps none. It reads only what you wrote and what `kiloflop setup`
got, and writes in a folder that no step of the build uses. So it can run at any time, beside `ninja` and beside itself.

objdiff runs it as a program, in the way it would run `make`: with the path of the file it wants.

    build/objdiff/src/farm/chicken.o        the object of a source, as build/link/src/farm/chicken.o in the build
    build/context/src/farm/chicken.cpp      the headers of a source, for a scratch on decomp.me
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from kiloflop.build.compile import compile_source
from kiloflop.build.fit import Fitter
from kiloflop.build.place import linked_files, make_plans
from kiloflop.editor.context import write_context
from kiloflop.errors import UserError, run
from kiloflop.formats.elf import ObjectFile
from kiloflop.game import Game

OBJECTS, CONTEXTS = "build/objdiff", "build/context"


def build_source(game: Game, source: str, folder: Path) -> None:
    """Make the objects of a source in `folder`, each at the path that it has in build/link. Those of its entries that
    aren't `complete` are among them. The current folder must be the game's, as for every step."""
    plans, names_elsewhere = make_plans(game, linked_files(game.modules), unfinished=source)
    settings = game.compile_settings(source)
    compiled = folder / f"{Path(source).name}.compiled.o"
    compile_source(game.toolchain / "mwccarm" / settings.compiler, Path(source), compiled, settings.flags,
                   game.unpacked_rom.parent)
    Fitter(source, ObjectFile.read(compiled), plans[source], set(names_elsewhere)).write(folder)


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
        build_source(game, sources[wanted], Path(folder))
        os.replace(Path(folder, target.relative_to(OBJECTS)), target)       # never half of a file, whoever reads it


def main() -> None:
    arguments = argparse.ArgumentParser(description="Build one file for objdiff.")
    arguments.add_argument("file", type=Path)
    build_for_objdiff(Game.load(Path.cwd()), arguments.parse_args().file.as_posix())


if __name__ == "__main__":
    run(main)
