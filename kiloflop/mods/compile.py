"""Compile a mod's sources: all of them, each time. They are few.

The original compiler has the flags of the game's own code, so a mod's code is what the game's would be. GCC makes the
objects of `--hybrid`, which the original linker has to take: see gcc/original.py.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from kiloflop.build.compile import compile_source
from kiloflop.errors import UserError
from kiloflop.formats.elf import ObjectFile
from kiloflop.game import Game
from kiloflop.gcc.compile import compile_with_gcc, gcc_flags
from kiloflop.gcc.headers import include_folders, write_headers
from kiloflop.gcc.original import read_gcc_object
from kiloflop.gcc.version import missing_version
from kiloflop.mods.declarations import read_declarations
from kiloflop.mods.description import Mod, Source
from kiloflop.mods.headers import write_native_headers

ASSEMBLY = re.compile(r"^\s*(?:static\s+)?asm\s+[\w:\s*]+\(", re.M)
OWN_HEADERS = Path(__file__).parent / "include"         # mod.h
# One section of each kind for a source, as the original compiler's objects have it in this link.
FOR_THE_ORIGINAL_LINKER = ["-fno-function-sections", "-fno-data-sections", "-fno-merge-constants",
                           "-fno-reorder-functions"]


def compile_mods(game: Game, mods: list[Mod], folder: Path, with_gcc: bool, macros: list[str]
                 ) -> dict[Source, ObjectFile]:
    """Compile every source into `folder`. `macros` are definitions for all of them."""
    flags = game.compile_settings("").flags
    game_headers = [game.root / each for each in include_folders(flags)]
    if with_gcc:
        if missing := missing_version():
            raise UserError(f"--hybrid {missing}.", "Arm's website and most Linux distributions have it.")
        write_headers(game, folder / "gcc-include")
        game_headers.insert(0, folder / "gcc-include")
    replaced = read_declarations([source for mod in mods for source in mod.sources]).replaced
    write_native_headers(list(replaced), game_headers, folder / "include")

    jobs = []
    for mod in mods:
        others = [each.include for each in mods if each is not mod]
        headers = [path for path in (mod.include, *others, OWN_HEADERS) if path.is_dir()]
        definitions = [f"-D{macro}" for macro in (*mod.macros, *macros)]
        for source in mod.sources:
            target = folder / "objects" / mod.name / Path(source.name).with_suffix(".o")
            settings = game.compile_settings(source.name)
            if source.path.suffix == ".s":
                own_flags = settings.flags if settings.flags != flags else ["-proc", "arm5TE"]
            else:
                own_flags = ["-i", (folder / "include").as_posix(), *flags, *mod.extra_flags, *definitions]
                own_flags += [part for path in headers for part in ("-i", path.resolve().as_posix())]
            jobs.append((source, target, settings.compiler, own_flags))

    for_gcc = {source for mod in mods for source in mod.sources if with_gcc and is_for_gcc(source)}

    def compile_one(job: tuple[Source, Path, str, list[str]]) -> str:
        source, target, compiler, own_flags = job
        target.parent.mkdir(parents=True, exist_ok=True)
        if source in for_gcc:
            translated = gcc_flags(source.name, own_flags, (folder / "gcc-include").as_posix())
            natives = ["-I", (folder / "include").as_posix()]           # before all others
            return compile_with_gcc(source.path, target, [*natives, *translated, *FOR_THE_ORIGINAL_LINKER])
        try:
            compile_source(game.toolchain / "mwccarm" / compiler, source.path, target, own_flags, game.root)
        except UserError as error:
            return str(error)
        return ""

    with ThreadPoolExecutor() as pool:
        errors = [f"{job[0]}:\n{error}" for job, error in zip(jobs, pool.map(compile_one, jobs), strict=True) if error]
    if errors:
        raise UserError("\n\n".join(errors))
    return {source: read_gcc_object(target) if source in for_gcc else ObjectFile.read(target)
            for source, target, _, _ in jobs}


def is_for_gcc(source: Source) -> bool:
    """GCC can't read a function in the original compiler's assembly, `asm void wait() { ... }`."""
    return source.path.suffix == ".cpp" and not ASSEMBLY.search(source.path.read_text(encoding="utf-8"))
