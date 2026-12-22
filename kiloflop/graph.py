"""Every step of the build, in the order it happens.

`kiloflop graph` turns the game's config into `build.ninja`, and `ninja` then runs the steps whose inputs changed:

    place    say where each source's code and data go             build/plan/<source>.json
    compile  run the original compiler on each source             build/obj/<source>.o
    fit      give the parts of that object the place they have    build/link/<source>.o
             in the game, and leave out what the game leaves out
    split    cut whatever has no source yet out of the ROM        build/link/delinks/
    script   write the linker script                              build/link/arm9.lcf
    link     join all of it into the game's modules               build/link/build/<module>.bin
    compare  check every module against the ROM's                 what `ninja` does unless told otherwise
    arm7     compile, link and compare the program of the DS's    build/arm7/arm7.bin
             second CPU
    rom      pack the modules into a ROM                          `ninja rom`

Each step is a module of `kiloflop.build`. All output goes to `build/`.

In ninja's terms, a step is a *rule*, which is its command, and one or more *edges*, each of which says what files the
command reads and writes. Before you change a step, know this about ninja:

- It runs an edge when an input is newer than an output, when an output is missing, or when the command changed.
- So an edge must name every file its command reads. A forgotten one means that a change goes unnoticed.
- With `restat`, a command may leave an output as it was, and then nothing after it runs.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from kiloflop.build import arm7
from kiloflop.build.place import LinkedFile, linked_files
from kiloflop.errors import UserError
from kiloflop.files import write_if_changed
from kiloflop.game import GAME_FILE, LIBRARIES_FILE, CompileSettings, Game
from kiloflop.tools import dsd_path, installed

HEADER = "# Written by `kiloflop graph` from kiloflop.toml and libraries.toml. Do not edit.\n"


class NinjaFile:
    """The text of a build.ninja file. Paths are relative to the game's folder."""

    def __init__(self) -> None:
        self.lines = [HEADER, "ninja_required_version = 1.10", "builddir = build", ""]

    def rule(self, name: str, command: list[str], description: str, **settings: str) -> None:
        self.lines += [f"rule {name}", f"  command = {' '.join(command)}", f"  description = {description}"]
        self.lines += [f"  {key} = {value}" for key, value in settings.items()]
        self.lines.append("")

    def edge(self, outputs: list[str], rule: str, inputs: list[str], also_reads: list[str] | None = None,
             **variables: str) -> None:
        """Say that `rule` makes `outputs` from `inputs`. The command can name `inputs` as `$in`. It doesn't name the
        files in `also_reads`, but runs again when one of them changes."""
        line = f"build {self.paths(outputs)}: {rule} {self.paths(inputs)}"
        if also_reads:
            line += f" | {self.paths(also_reads)}"
        self.lines.append(line)
        self.lines += [f"  {key} = {value}" for key, value in variables.items()]

    @staticmethod
    def paths(paths: list[str]) -> str:
        return " ".join(path.replace("$", "$$").replace(" ", "$ ").replace(":", "$:") for path in paths)


def step(name: str) -> list[str]:
    """The command for one of Kiloflop's own steps."""
    return [quote(sys.executable), "-m", f"kiloflop.build.{name}"]


def step_code(*names: str) -> list[str]:
    """The files of a step's own code: a new version of Kiloflop runs the step again."""
    package = Path(__file__).parent
    return [(package / f"{name}.py").as_posix() for name in names]


def write_graph(game: Game) -> None:
    ninja = NinjaFile()
    files = linked_files(game.modules)
    check_exceptions(game, files)

    def path(file: Path) -> str:
        return Path(os.path.relpath(file, game.root)).as_posix()

    # What the user or dsd wrote, and the steps read.
    settings = [name for name in (GAME_FILE, LIBRARIES_FILE) if (game.root / name).is_file()]
    layout = [path(game.dsd_config), *(path(module.delinks) for module in game.modules)]
    symbols = [path(module.symbols) for module in game.modules]
    relocations = [path(module.relocations) for module in game.modules]
    arm7_layout = [path(game.arm7.layout)] if game.arm7 else []
    unpacked_rom = path(game.extracted_rom)
    dsd = path(installed(dsd_path(game.toolchain)))

    # This file itself. ninja runs this step first and starts over with the new graph. `generator` tells it that a
    # changed command, such as another path to Python, is no reason to do so.
    ninja.rule("graph", [quote(sys.executable), "-m", "kiloflop", "graph"], "Write build.ninja", generator="1",
               restat="1")
    ninja.edge(["build.ninja"], "graph", [*settings, *layout],
               [*arm7_layout, *step_code("graph", "game", "build/place", "build/arm7", "formats/dsd")])

    # place. delinks.txt marks a source `complete` when it has all of its code: only then is it built from source.
    # A source gives several objects when it is in several places.
    objects = defaultdict(list)
    for file in files:
        if file.entry.complete:
            objects[file.entry.source].append(f"build/link/{file.object_path}")
    plans = {source: f"build/plan/{source}.json" for source in objects}
    names_elsewhere = "build/plan/names_elsewhere.json"
    link_config = ["build/link/config/config.yaml",
                   *(f"build/link/config/{module.name}.delinks.txt" for module in game.modules)]
    ninja.rule("place", step("place"), "Place every source's code and data", restat="1")
    ninja.edge([names_elsewhere, *link_config, *plans.values()], "place", [*settings, *layout, *symbols],
               step_code("build/place", "game", "formats/dsd"))

    # compile. ninja writes the flags to a file and passes its name: a failed command is then short enough to read.
    # The step lists the headers it found in $stem.d, and ninja remembers them as inputs.
    binaries_from = quote(f"{unpacked_rom}/..")
    ninja.rule("compile", [*step("compile"), "$compiler $in $out --flags $stem.flags --data", binaries_from],
               "Compile $in", rspfile="$stem.flags", rspfile_content="$flags", depfile="$stem.d", deps="gcc")
    for source in objects:
        compile_edge(ninja, game, source, f"build/obj/{source}", game.compile_settings(source))

    # fit
    ninja.rule("fit", [*step("fit"), f"$source $in {names_elsewhere} build/link"], "Fit $source", restat="1")
    for source, fitted in objects.items():
        ninja.edge(fitted, "fit", [f"build/obj/{source}.o", plans[source]],
                   [names_elsewhere, *step_code("build/fit", "formats/elf")], source=quote(source))

    # split
    ninja.rule("split", [*step("split"), quote(dsd), "$in $out"], "Split the ROM")
    ninja.edge(["build/link/delinks.stamp"], "split", link_config[:1],
               [dsd, *link_config[1:], *symbols, *relocations, f"{unpacked_rom}/config.yaml",
                *step_code("build/split")])

    # script
    script = ["build/link/arm9.lcf", "build/link/objects.txt"]
    ninja.rule("script", step("script"), "Write the linker script")
    ninja.edge(script, "script", link_config,
               [dsd, *settings, *layout, *symbols, *step_code("build/script", "build/place", "game")])

    # link
    program = "build/link/game.elf"
    binaries = [f"build/link/build/{module.binary.name}" for module in game.modules]
    linker = path(game.toolchain / "mwccarm" / game.linker / "mwldarm.exe")
    ninja.rule("link", step("link"), "Link the game")
    ninja.edge([program, *binaries], "link",
               ["build/link/delinks.stamp", *script, *(each for fitted in objects.values() for each in fitted)],
               [linker, *settings, *step_code("build/link", "game")])

    # compare
    ninja.rule("compare", [*step("compare"), "$out"], "Compare with the ROM")
    ninja.edge(["build/compare.stamp"], "compare", [program], [*layout, *symbols, *step_code("build/compare")])
    defaults = ["build/compare.stamp"]

    # arm7
    arm7_program = []
    if game.arm7:
        arm7_program = ["build/arm7/arm7.bin"]
        contents = arm7.read_layout(game.arm7.layout)
        for source in contents.sources:
            compile_edge(ninja, game, source, f"build/arm7/{arm7.object_stem(source)}",
                         game.arm7.compile_settings(source))
        ninja.rule("arm7", step("arm7"), "Link the ARM7 program and compare it with the ROM's")
        ninja.edge(arm7_program, "arm7",
                   [f"build/arm7/{arm7.object_stem(source)}.o" for source in contents.sources],
                   [*settings, *arm7_layout, *contents.libraries, *step_code("build/arm7")])
        defaults += arm7_program

    # rom
    rom = f"build/{game.name}.nds"
    ninja.rule("rom", [*step("rom"), "$out"], "Pack $out")
    ninja.edge([rom], "rom", [program, *arm7_program], [dsd, f"{unpacked_rom}/config.yaml", *step_code("build/rom")])
    ninja.edge(["rom"], "phony", [rom])                 # a short name for it: `ninja rom`

    ninja.lines += ["", f"default {' '.join(defaults)}", ""]
    write_if_changed(game.root / "build.ninja", "\n".join(ninja.lines))


def check_exceptions(game: Game, files: list[LinkedFile]) -> None:
    for rule in game.exceptions:
        if not any(rule.matching_pattern(file.entry.source) for file in files):
            raise UserError(f"An [[exception]] in {GAME_FILE} is for {', '.join(rule.files)}, but the game has no such "
                            "source.", "Correct the path, or take the exception out.")


def compile_edge(ninja: NinjaFile, game: Game, source: str, stem: str, settings: CompileSettings) -> None:
    if not (game.root / source).is_file():
        raise UserError(f"{source} is listed in the game's config, but there is no such file.",
                        "If it belongs to a library, run `kiloflop setup`. If not, add the file, or take its entry "
                        "out of delinks.txt.")
    if not settings.compiler:
        raise UserError(f"No rule in {GAME_FILE} says how to compile {source}.", "Add one: see docs/config.md.")
    compiler = f"toolchain/mwccarm/{settings.compiler}"
    program = f"{compiler}/{'mwasmarm' if source.endswith('.s') else 'mwccarm'}.exe"
    if not (game.root / program).is_file():
        raise UserError(f"{source} needs the compiler {settings.compiler}, but {program} does not exist.",
                        "Run `kiloflop setup` to get the compilers. If you have them, check the version in "
                        f"{GAME_FILE}.")
    ninja.edge([f"{stem}.o"], "compile", [source], [program, *step_code("build/compile")],
               compiler=compiler, flags=shlex.join(settings.flags).replace("$", "$$"), stem=stem)


def quote(argument: str) -> str:
    """An argument as it must stand in build.ninja, which runs commands through a shell everywhere but on Windows."""
    quoted = subprocess.list2cmdline([argument]) if sys.platform == "win32" else shlex.quote(argument)
    return quoted.replace("$", "$$")
