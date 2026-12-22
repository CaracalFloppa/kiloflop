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

A step is a rule (the command) and one or more edges (its files). Each command is a module of
`kiloflop.build`. All output goes to `build/`.
"""
from __future__ import annotations

import shlex
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from kiloflop.build import arm7
from kiloflop.build.place import linked_files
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
        """Say that `rule` makes `outputs` from `inputs`. It runs again when a file in `also_reads` changes too."""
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


def step_files(*names: str) -> list[str]:
    """The files of a step's own code: a new version of Kiloflop runs the step again."""
    package = Path(__file__).parent
    return [(package / f"{name}.py").as_posix() for name in names]


def write_graph(game: Game) -> None:
    ninja = NinjaFile()
    files = linked_files(game.modules)
    config = [path.relative_to(game.root).as_posix() for path in
              [game.dsd_config, *(path for module in game.modules for path in (module.delinks, module.symbols))]]
    relocations = [path.replace("symbols.txt", "relocs.txt") for path in config if path.endswith("symbols.txt")]
    settings = [name for name in (GAME_FILE, LIBRARIES_FILE) if (game.root / name).is_file()]

    # This file itself. ninja runs this step first and starts over with the new graph.
    ninja.rule("graph", [quote(sys.executable), "-m", "kiloflop", "graph"], "Write build.ninja", generator="1",
               restat="1")
    arm7_layout = [game.arm7.layout.relative_to(game.root).as_posix()] if game.arm7 else []
    ninja.edge(["build.ninja"], "graph", [*settings, *(path for path in config if not path.endswith("symbols.txt"))],
               [*arm7_layout, *step_files("graph", "game", "build/place", "build/arm7", "formats/dsd")])

    # place
    parts = defaultdict(list)
    for file in files:
        if file.entry.complete:
            parts[file.entry.source].append(f"build/link/{file.object_path}")
    for rule in game.exceptions:
        if not any(rule.matching_pattern(file.entry.source) for file in files):
            raise UserError(f"An [[exception]] in {GAME_FILE} is for {', '.join(rule.files)}, but the game has no such "
                            "source.", "Correct the path, or take the exception out.")
    plans = {source: f"build/plan/{source}.json" for source in parts}
    link_config = ["build/link/config/config.yaml",
                   *(f"build/link/config/{module.name}.delinks.txt" for module in game.modules)]
    ninja.rule("place", step("place"), "Place every source's code and data", restat="1")
    ninja.edge(["build/plan/names_elsewhere.json", *link_config, *plans.values()], "place", [*settings, *config],
               step_files("build/place", "game", "formats/dsd"))

    # compile
    extracted = game.extracted_rom.relative_to(game.root).as_posix()
    ninja.rule("compile", [*step("compile"), "$compiler $in $out --data", quote(f"{extracted}/.."), "-- $flags"],
               "Compile $in", depfile="$object.d", deps="gcc")
    for source in parts:
        compile_edge(ninja, game, source, f"build/obj/{source}", game.compile_settings(source))

    # fit
    ninja.rule("fit", [*step("fit"), "$source $in build/plan/names_elsewhere.json build/link"], "Fit $source",
               restat="1")
    for source, objects in parts.items():
        ninja.edge(objects, "fit", [f"build/obj/{source}.o", plans[source]],
                   ["build/plan/names_elsewhere.json", *step_files("build/fit", "formats/elf")], source=quote(source))

    # split
    dsd = installed(dsd_path(game.toolchain)).relative_to(game.root)
    ninja.rule("split", [*step("split"), quote(dsd.as_posix()), "$in $out"], "Split the ROM")
    ninja.edge(["build/link/delinks.stamp"], "split", link_config[:1],
               [*link_config[1:], *config, *relocations, f"{extracted}/config.yaml"])

    # script
    script = ["build/link/arm9.lcf", "build/link/objects.txt"]
    ninja.rule("script", step("script"), "Write the linker script")
    ninja.edge(script, "script", link_config, [*settings, *config, *step_files("build/script", "build/place", "game")])

    # link
    ninja.rule("link", step("link"), "Link the game")
    objects = [path for paths in parts.values() for path in paths]
    program = "build/link/game.elf"
    binaries = [f"build/link/build/{module.binary.name}" for module in game.modules]
    ninja.edge([program, *binaries], "link", ["build/link/delinks.stamp", *script, *objects],
               [*settings, *step_files("build/link", "game")])

    # compare
    ninja.rule("compare", [*step("compare"), "$out"], "Compare with the ROM")
    ninja.edge(["build/compare.stamp"], "compare", [program], [*config, *step_files("build/compare")])
    defaults = ["build/compare.stamp"]

    # arm7
    arm7_program = []
    if game.arm7:
        arm7_program = ["build/arm7/arm7.bin"]
        layout = arm7.read_layout(game.arm7.layout)
        for source in layout.sources:
            compile_edge(ninja, game, source, f"build/arm7/{arm7.object_stem(source)}",
                         game.arm7.compile_settings(source))
        ninja.rule("arm7", step("arm7"), "Link the ARM7 program and compare it with the ROM's")
        ninja.edge(arm7_program, "arm7",
                   [f"build/arm7/{arm7.object_stem(source)}.o" for source in layout.sources],
                   [*settings, *arm7_layout, *layout.libraries, *step_files("build/arm7")])
        defaults += arm7_program

    # rom
    rom = f"build/{game.name}.nds"
    ninja.rule("rom", [*step("rom"), "$out"], "Pack $out")
    ninja.edge([rom], "rom", [program, *arm7_program], [f"{extracted}/config.yaml", *step_files("build/rom")])
    ninja.edge(["rom"], "phony", [rom])

    ninja.lines += ["", f"default {' '.join(defaults)}", ""]
    write_if_changed(game.root / "build.ninja", "\n".join(ninja.lines))


def compile_edge(ninja: NinjaFile, game: Game, source: str, stem: str, settings: CompileSettings) -> None:
    if not (game.root / source).is_file():
        raise UserError(f"{source} is listed in the game's config, but there is no such file.",
                        "Add the file, or take its entry out of delinks.txt.")
    if not settings.compiler:
        raise UserError(f"No rule in {GAME_FILE} says how to compile {source}.", "Add one: see docs/config.md.")
    compiler = f"toolchain/mwccarm/{settings.compiler}"
    if not (game.root / compiler).is_dir():
        raise UserError(f"{source} needs the compiler {settings.compiler}, but {compiler} does not exist.",
                        f"Check the version in {GAME_FILE}, or put the compiler there.")
    ninja.edge([f"{stem}.o"], "compile", [source], step_files("build/compile"),
               compiler=compiler, flags=" ".join(quote(flag) for flag in settings.flags), object=stem)


def quote(argument: str) -> str:
    """An argument as it must stand in build.ninja, which runs commands through a shell everywhere but on Windows."""
    quoted = subprocess.list2cmdline([argument]) if sys.platform == "win32" else shlex.quote(argument)
    return quoted.replace("$", "$$")
