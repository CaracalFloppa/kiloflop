"""Every step of the build, in the order it happens.

`kiloflop setup` turns the game's config into `build.ninja`, and `ninja` then runs the steps whose inputs changed:

    place    say where each source's code and data go             build/plan/<source>.json
    compile  run the original compiler on each source             build/obj/<source>.o
    fit      give the parts of that object the place they have    build/link/<source>.o
             in the game, and leave out what the game leaves out
    split    cut whatever has no source yet out of the ROM        build/link/delinks/
    script   write the linker script                              build/link/arm9.lcf
    link     join all of it into the game's modules               build/link/build/<module>.bin
    arm7     compile and link the program of the DS's second CPU  build/arm7/arm7.bin
    compare  check every module against the ROM's                 what a plain `ninja` ends with
    rom      pack the modules into a ROM                          `ninja rom`

Each step is a file in kiloflop/build. More branches start from the same sources:

    editor   write the project files of objdiff and of clangd,    objdiff.json, compile_commands.json
             which a code editor uses: kiloflop/editor            (`ninja` keeps them up to date)
    gcc      build the game with GCC instead: kiloflop/gcc        `ninja gcc`
    check    answer eleven questions about the game, from its     `ninja check`
             bytes to the links in its documents: kiloflop/checks
    progress count what matches: kiloflop/progress.py             `ninja progress`

A game with further versions (`[[version]]` in its config) has place to compare once more for each, in `build/VERSION/`:
`ninja VERSION`. With them come rom, progress, and those checks whose answer is another one for each version.

`kiloflop mod` and `kiloflop shift` link once more, from the objects that these steps left: kiloflop/mods and shift.py.

Nothing here runs ninja itself. objdiff and `kiloflop diff` build one source without it: build/one_source.py.

All output goes to `build/`, but for the two files of `editor`, which those programs look for at the top of the game's
folder. Without a ROM, a game can't be linked, and the graph has only what works: most checks.

In ninja's terms, a step is a *rule*, which is its command, and one or more *edges*, each of which says what files the
command reads and writes. Before you change a step, know this about ninja:

- It runs an edge when an input is newer than an output, when an output is missing, or when the command changed.
- So an edge must name every file its command reads, Kiloflop's own code included (`step_code`). A forgotten one means
  that a change goes unnoticed.
- With `restat`, a command may leave an output as it was, and then nothing after it runs.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from collections import defaultdict
from functools import cache
from pathlib import Path

import clang_tidy

from kiloflop.build import arm7
from kiloflop.build.place import linked_files, own_sources
from kiloflop.checks import CHECKS, NEVER_COUNTED
from kiloflop.checks.lint import clang_flags
from kiloflop.errors import UserError
from kiloflop.files import write_if_changed
from kiloflop.game import GAME_FILE, LIBRARIES_FILE, CompileSettings, Game
from kiloflop.gcc.compile import gcc_flags
from kiloflop.gcc.headers import headers_to_copy
from kiloflop.tools import dsd_path, installed, metrowerks_command, program_path

HEADER = "# Written by `kiloflop setup` from kiloflop.toml and libraries.toml. Do not edit.\n"


class NinjaFile:
    """The text of a build.ninja file. Paths are relative to the game's folder."""

    def __init__(self) -> None:
        self.version = ""               # of the game, which the rules that come now are for. Each has its own
        self.lines = [HEADER, "ninja_required_version = 1.10", "builddir = build", ""]

    def rule(self, name: str, command: list[str], description: str, **settings: str) -> None:
        self.lines += [f"rule {self.rule_name(name)}", f"  command = {' '.join(command)}",
                       f"  description = {f'{self.version}: ' if self.version else ''}{description}"]
        self.lines += [f"  {key} = {value}" for key, value in settings.items()]
        self.lines.append("")

    def edge(self, outputs: list[str], rule: str, inputs: list[str], also_reads: list[str] | None = None,
             **variables: str) -> None:
        """Say that `rule` makes `outputs` from `inputs`. The command can name `inputs` as `$in`. It doesn't name the
        files in `also_reads`, but runs again when one of them changes."""
        line = f"build {self.paths(outputs)}: {self.rule_name(rule)} {self.paths(inputs)}"
        if also_reads:
            line += f" | {self.paths(also_reads)}"
        self.lines.append(line)
        self.lines += [f"  {key} = {value}" for key, value in variables.items()]

    def rule_name(self, name: str) -> str:
        return f"{name}-{self.version}" if self.version and name != "phony" else name

    def target(self, name: str) -> str:
        """What to type after `ninja` for a step that makes no file of that name: `check`, or `rev1-check`."""
        return f"{self.version}-{name}" if self.version else name

    @staticmethod
    def paths(paths: list[str]) -> str:
        return " ".join(path.replace("$", "$$").replace(" ", "$ ").replace(":", "$:") for path in paths)


def step(name: str, game: Game | None = None) -> list[str]:
    """The command for one of Kiloflop's own steps, by its file: `build/place`. A step that loads the game gets it here,
    to be told in which version."""
    command = [quote(sys.executable), "-m", f"kiloflop.{name.replace('/', '.')}"]
    return [*command, "--version", game.version] if game and game.version else command


@cache
def step_code(*names: str) -> list[str]:
    """A step's own code, `build/fit.py`, and everything of Kiloflop that it imports: a change there runs it again."""
    package = Path(__file__).parent
    waiting, found = [package / name for name in names], set()
    while waiting:
        file = waiting.pop()
        if file not in found and file.is_file():
            found.add(file)
            imports = re.findall(r"^from (kiloflop[.\w]*) import (\([^)]*|.*)", file.read_text("utf-8"), re.M)
            for module, members in imports:
                source = package.parent.joinpath(*module.split("."))
                waiting += [source.with_suffix(".py"), source / "__init__.py",
                            *(source / f"{member}.py" for member in re.findall(r"\w+", members))]
    return sorted(file.as_posix() for file in found)


def write_graph(game: Game) -> None:
    ninja = NinjaFile()
    check_exceptions(game)
    check_count_only(game)
    add_setup(ninja, game)
    project_files = add_version(ninja, game)
    for version in game.versions[1:]:
        ninja.version = version.version
        add_version(ninja, version)
    ninja.lines += ["", f"default {'build/compare.stamp' if game.has_rom else 'check'} {' '.join(project_files)}", ""]
    write_if_changed(game.root / "build.ninja", "\n".join(ninja.lines))


def settings_files(game: Game) -> list[str]:
    return [name for name in (GAME_FILE, LIBRARIES_FILE) if (game.root / name).is_file()]


def layout_files(game: Game) -> list[str]:
    """What dsd wrote about where things are."""
    return [path_of(game, game.dsd_config), *(path_of(game, module.delinks) for module in game.modules)]


def add_setup(ninja: NinjaFile, game: Game) -> None:
    # setup, which writes this very file. When something changed that setup reads, ninja runs it before all else, and
    # starts over with the new graph. `generator` tells ninja that a changed command, such as another path to Python, is
    # no reason to. The `phony` edge makes a file that is gone count as a change: without it, ninja stops there.
    read_by_setup = [*settings_files(game), *(path for version in game.versions for path in layout_files(version)),
                     *([path_of(game, game.arm7.layout)] if game.arm7 else []),
                     *(path_of(game, library.sources) for library in game.libraries if library.sources),
                     *(name for name in ("requirements.txt", ".clang-tidy") if (game.root / name).is_file()),
                     *step_code("setup/run.py", "setup/downloads.toml")]
    ninja.rule("setup", step("setup/run"), "Set up", generator="1", restat="1")
    unpacked = [unpacked_config(version) for version in game.versions if version.has_rom]
    ninja.edge(["build.ninja", *unpacked], "setup", read_by_setup)
    ninja.edge(read_by_setup, "phony", [])


def add_version(ninja: NinjaFile, game: Game) -> list[str]:
    """All steps for one version of the game. Returns the files that code editors use, which only the first one has."""
    files = linked_files(game.modules)
    # What the user or dsd wrote, and the steps read.
    settings, layout = settings_files(game), layout_files(game)
    symbols = [path_of(game, module.symbols) for module in game.modules]
    relocations = [path_of(game, module.relocations) for module in game.modules]
    arm7_layout = [path_of(game, game.arm7.layout)] if game.arm7 else []
    unpacked_rom = path_of(game, game.unpacked_rom)
    dsd = path_of(game, installed(dsd_path(game.toolchain)))
    build = path_of(game, game.build)

    if not game.has_rom:                # a step that needs the ROM stops here, with setup's message about it
        ninja.rule("unpack", [*step("setup/run"), "--needs-rom", quote(game.version)] if game.other_versions else
                   [quote(sys.executable), "-m", "kiloflop", "setup"], "Unpack the ROM")
        ninja.edge([unpacked_config(game)], "unpack", [])
        if game.version:                # what can be checked without a ROM is about the first version
            for target in (game.version, *map(ninja.target, ("rom", "check", "progress"))):
                ninja.edge([target], "phony", [unpacked_config(game)])
            return []

    # place. delinks.txt marks a source `complete` when it has all of its code: only then is it built from source.
    # A source gives several objects when it is in several places.
    objects = defaultdict(list)
    for file in files:
        if file.entry.complete:
            objects[file.entry.source].append(f"{build}/link/{file.object_path}")
    plans = {source: f"{build}/plan/{source}.json" for source in objects}
    names_elsewhere = f"{build}/plan/names_elsewhere.json"
    link_config = [f"{build}/link/config/config.yaml",
                   *(f"{build}/link/config/{module.name}.delinks.txt" for module in game.modules)]
    ninja.rule("place", step("build/place", game), "Place every source's code and data", restat="1")
    ninja.edge([names_elsewhere, *link_config, *plans.values()], "place", [*settings, *layout, *symbols],
               step_code("build/place.py"))

    # compile. ninja writes the flags to a file and passes its name: a failed command is then short enough to read.
    # The step lists the headers it found in $stem.d, and ninja remembers them as inputs.
    binaries_from = quote(f"{unpacked_rom}/..")
    ninja.rule("compile", [*step("build/compile"), "$compiler $in $out --flags $stem.flags --data", binaries_from],
               "Compile $in", rspfile="$stem.flags", rspfile_content="$flags", depfile="$stem.d", deps="gcc")
    for source in objects:
        compile_edge(ninja, game, source, f"{build}/obj/{source}", game.compile_settings(source))

    # fit
    fitted_objects = [each for fitted in objects.values() for each in fitted]
    ninja.rule("fit", [*step("build/fit"), f"$source $in {names_elsewhere} {build}/link"], "Fit $source", restat="1")
    for source, fitted in objects.items():
        ninja.edge(fitted, "fit", [f"{build}/obj/{source}.o", plans[source]],
                   [names_elsewhere, *step_code("build/fit.py")], source=quote(source))

    # split
    ninja.rule("split", [*step("build/split"), quote(dsd), "$in $out"], "Split the ROM")
    ninja.edge([f"{build}/link/delinks.stamp"], "split", link_config[:1],
               [dsd, *link_config[1:], *symbols, *relocations, unpacked_config(game),
                *step_code("build/split.py")])

    # script
    script = [f"{build}/link/arm9.lcf", f"{build}/link/objects.txt"]
    ninja.rule("script", step("build/script", game), "Write the linker script")
    ninja.edge(script, "script", link_config,
               [dsd, *settings, *layout, *symbols, *step_code("build/script.py")])

    # link
    program, link_map = f"{build}/link/game.elf", f"{build}/link/game.elf.xMAP"
    binaries = [f"{build}/link/build/{module.binary.name}" for module in game.modules]
    ninja.rule("link", step("build/link", game), "Link the game")
    ninja.edge([program, link_map, *binaries], "link",
               [f"{build}/link/delinks.stamp", *script, *fitted_objects],
               [*metrowerks(game, game.linker, "mwldarm.exe"), *settings, *step_code("build/link.py")])

    # arm7
    arm7_program = []
    if game.arm7:
        arm7_program = [f"{build}/arm7/arm7.bin"]
        contents = arm7.read_layout(game.arm7.layout)
        for source in contents.sources:
            compile_edge(ninja, game, source, f"{build}/arm7/{arm7.object_stem(source)}",
                         game.arm7.compile_settings(source))
        if contents.gaps:
            arm7_layout += [unpacked_config(game), *([path_of(game, game.arm7.symbols)] if game.arm7.symbols else [])]
        ninja.rule("arm7", step("build/arm7", game), "Link the ARM7 program")
        ninja.edge(arm7_program, "arm7",
                   [f"{build}/arm7/{arm7.object_stem(source)}.o" for source in contents.sources],
                   [*metrowerks(game, game.arm7.linker, "mwldarm.exe"), *settings, *arm7_layout,
                    *contents.libraries, *step_code("build/arm7.py")])

    # compare
    ninja.rule("compare", [*step("build/compare", game), "$out"], "Compare with the ROM")
    ninja.edge([f"{build}/compare.stamp"], "compare", [program, *arm7_program],
               [unpacked_config(game), *layout, *symbols, *step_code("build/compare.py")])

    # rom
    rom = f"{build}/{game.name}.nds"
    ninja.rule("rom", [*step("build/rom", game), "$out"], "Pack $out")
    ninja.edge([rom], "rom", [program, *arm7_program],
               [dsd, *settings, unpacked_config(game), *step_code("build/rom.py")])
    ninja.edge([ninja.target("rom")], "phony", [rom])   # a short name for it: `ninja rom`

    originals, made_by = f"{build}/link/delinks.stamp", {"link": [program], "arm7": arm7_program, "rom": [rom]}
    if game.version:
        ninja.edge([game.version], "phony", [f"{build}/compare.stamp"])
        add_checks(ninja, game, [*settings, *layout], made_by)
        add_objdiff(ninja, game, [f"{build}/progress/objdiff.json"], [*settings, *layout, *symbols], link_config)
        add_progress(ninja, game, [originals, *fitted_objects])
        return []

    sources = own_sources(game, files)
    original_link = [originals, *script, *fitted_objects]
    gcc_errors = add_gcc(ninja, game, sources, original_link if game.has_rom else [], arm7_program)
    findings = add_lint(ninja, game, sources)
    add_checks(ninja, game, [*settings, *layout], {**made_by, "gcc": [gcc_errors], "lint": findings})
    project_files = add_editor(ninja, game, [*settings, *layout, *symbols], link_config)
    add_progress(ninja, game, [originals, *fitted_objects])
    return project_files


def add_editor(ninja: NinjaFile, game: Game, config: list[str], link_config: list[str]) -> list[str]:
    """The files that objdiff and a code editor look for at the top of the game's folder. Returns those files."""
    ninja.rule("compile-commands", step("editor/compile_commands"), "Write $out", restat="1")
    ninja.edge(["compile_commands.json"], "compile-commands", [],
               [*config, "build/gcc/include.stamp",         # clangd reads the headers that were translated for GCC
                *step_code("editor/compile_commands.py")])
    if not game.has_rom:
        return ["compile_commands.json"]

    add_objdiff(ninja, game, ["objdiff.json", "build/progress/objdiff.json"], config, link_config)
    return ["objdiff.json", "compile_commands.json"]


def add_objdiff(ninja: NinjaFile, game: Game, projects: list[str], config: list[str], link_config: list[str]) -> None:
    ninja.rule("objdiff", step("editor/objdiff", game), "Write objdiff.json", restat="1")
    ninja.edge(projects, "objdiff", [],
               [*config, *link_config, f"{path_of(game, game.build)}/link/delinks.stamp",
                path_of(game, dsd_path(game.toolchain)), *step_code("editor/objdiff.py")])


def add_progress(ninja: NinjaFile, game: Game, objects: list[str]) -> None:
    """`ninja progress`. objdiff compares every source with the original, and writes the report for decomp.dev."""
    if not game.has_rom:
        ninja.edge(["progress"], "phony", [unpacked_config(game)])
        return
    folder = f"{path_of(game, game.build)}/progress"
    report = f"{folder}/report.json"
    objdiff = path_of(game, program_path(game.toolchain, "objdiff-cli"))
    ninja.rule("count", [quote(objdiff), f"-L warn report generate --project {folder} --format json --output $out"],
               "Count what matches")
    ninja.edge([report], "count", [], [f"{folder}/objdiff.json", objdiff, *objects])
    ninja.rule("progress", step("progress", game), "Progress")
    ninja.edge([ninja.target("progress")], "progress", [report])        # no file, so ninja prints the totals every time


def add_gcc(ninja: NinjaFile, game: Game, sources: list[str], original_link: list[str], arm7_program: list[str]
            ) -> str:
    """The build with GCC. Returns the file that says what went wrong in it."""
    # Nothing makes `always`, so ninja runs this step every time. The others follow only if the answer is a new one.
    version, headers, errors = "build/gcc/version.txt", "build/gcc/include.stamp", "build/gcc/errors.txt"
    ninja.rule("gcc-version", [*step("gcc/version"), "$out"], "Look for GCC", restat="1")
    ninja.edge([version], "gcc-version", [], ["always"])
    ninja.edge(["always"], "phony", [])

    ninja.rule("gcc-headers", [*step("gcc/headers"), "$out"], "Translate the library headers for GCC", restat="1")
    ninja.edge([headers], "gcc-headers", [], [GAME_FILE, *step_code("gcc/headers.py"),
                                              *(path.relative_to(game.root).as_posix()
                                                for _, path in headers_to_copy(game))])

    ninja.rule("gcc-compile", [*step("gcc/compile"), version, "$in $out --flags $stem.flags"], "Compile $in with GCC",
               rspfile="$stem.flags", rspfile_content="$flags", depfile="$stem.d", deps="gcc")
    for source in sources:
        stem = f"build/gcc/obj/{source}"
        flags = shlex.join(gcc_flags(source, game.compile_settings(source).flags)).replace("$", "$$")
        ninja.edge([f"{stem}.o"], "gcc-compile", [source], [version, headers, *step_code("gcc/compile.py")], stem=stem,
                   flags=flags)

    ninja.rule("gcc-link", [*step("gcc/link"), "$out"], "Link the GCC build")
    ninja.edge([errors], "gcc-link", [f"build/gcc/obj/{source}.o" for source in sources],
               [version, *original_link, *step_code("gcc/link.py", "gcc/runtime.s", "gcc/runtime_copy.s")])

    rom = f"build/{game.name}-gcc.nds"
    ninja.rule("gcc-rom", [*step("gcc/rom"), "$out"], "Pack $out")
    ninja.edge([rom], "gcc-rom", [errors, *arm7_program],
               [path_of(game, dsd_path(game.toolchain)), GAME_FILE, unpacked_config(game), *step_code("gcc/rom.py")])
    ninja.edge(["gcc"], "phony", [rom])
    return errors


def add_lint(ninja: NinjaFile, game: Game, sources: list[str]) -> list[str]:
    """clang-tidy on each source, which takes seconds for some. The `lint` check collects what it finds."""
    settings = [name for name in (".clang-tidy",) if (game.root / name).is_file()]
    if not settings:
        return []
    ninja.rule("lint", [*step("checks/lint"), "$in $out --flags $stem.flags"], "Lint $in", rspfile="$stem.flags",
               rspfile_content="$flags", depfile="$stem.d", deps="gcc", restat="1")
    findings = {source: f"build/lint/{source}.txt" for source in sources}
    program = Path(clang_tidy.get_executable("clang-tidy")).as_posix()
    for source, path in findings.items():
        flags = shlex.join(clang_flags(source, game.compile_settings(source).flags)).replace("$", "$$")
        ninja.edge([path], "lint", [source],
                   ["build/gcc/include.stamp", *settings, program, *step_code("checks/lint.py")],
                   stem=path.removesuffix(".txt"), flags=flags)
    return list(findings.values())


def add_checks(ninja: NinjaFile, game: Game, config: list[str], made_by: dict[str, list[str]]) -> None:
    """`ninja check`. Each check says which files it read, in the form that GCC uses for headers, and runs again when
    one of them changes. All read the files in `config`. `made_by` has the results of the build's steps, some of which a
    check may need."""
    build = path_of(game, game.build)
    checks = [check for check in CHECKS if check.of_each_version or not game.version]
    ninja.rule("check", [*step("checks/run", game), "$check $out"], "Check $check", depfile=f"{build}/check/$check.d",
               deps="gcc")
    for check in checks:
        inputs = [path for name in check.after for path in made_by[name] if game.has_rom or name != "link"]
        rom = [unpacked_config(game)] if check.needs_rom else []
        if rom and not game.has_rom:
            inputs = rom = []                           # the check only says that it needs the ROM
        code = step_code("checks/run.py", f"checks/{check.name}.py")
        ninja.edge([f"{build}/check/{check.name}.json"], "check", inputs, [*config, *rom, *code], check=check.name)
    # `check` is not the name of a file, so ninja prints the table every time.
    ninja.rule("report", step("checks/report", game), "Report")
    ninja.edge([ninja.target("check")], "report",
               [f"{build}/check/{check.name}.json" for check in checks])


def check_exceptions(game: Game) -> None:
    versions = game.versions
    files = [file for version in versions for file in linked_files(version.modules)]
    for rule in (rule for version in versions for rule in version.exceptions):
        if not any(rule.matching_pattern(file.entry.source) for file in files):
            table = "An [[exception]]" if rule in game.exceptions else "A [[version.build]]"
            raise UserError(f"{table} in {GAME_FILE} is for {', '.join(rule.files)}, but the game has no such source.",
                            "Correct the path, or take the rule out.")


def check_count_only(game: Game) -> None:
    countable = [check.name for check in CHECKS if check.name not in NEVER_COUNTED]
    for name in game.checks.count_only:
        if name in NEVER_COUNTED:
            raise UserError(f"`count_only` in {GAME_FILE} has {name}, which says whether the code is the game's.",
                            "Take it out, and correct what the check finds.")
        if name not in countable:
            raise UserError(f"`count_only` in {GAME_FILE} has {name}, and there is no such check.",
                            f"It can have: {', '.join(countable)}.")


def compile_edge(ninja: NinjaFile, game: Game, source: str, stem: str, settings: CompileSettings) -> None:
    if not (game.root / source).is_file():
        raise UserError(f"{source} is listed in the game's config, but there is no such file.",
                        "If it belongs to a library, run `kiloflop setup`. If not, add the file, or take its entry "
                        "out of delinks.txt.")
    if not settings.compiler:
        raise UserError(f"No rule in {GAME_FILE} says how to compile {source}.", "Add one: see docs/config.md.")
    *wibo, program = metrowerks(game, settings.compiler, "mwasmarm.exe" if source.endswith(".s") else "mwccarm.exe")
    if not (game.root / program).is_file():
        raise UserError(f"{source} needs the compiler {settings.compiler}, but {program} does not exist.",
                        "Run `kiloflop setup` to get the compilers. If you have them, check the version in "
                        f"{GAME_FILE}.")
    data = [unpacked_config(game)] if source.endswith(".s") else []         # it may take tables from the ROM
    ninja.edge([f"{stem}.o"], "compile", [source], [*wibo, program, *data, *step_code("build/compile.py")],
               compiler=program.rpartition("/")[0], flags=shlex.join(settings.flags).replace("$", "$$"), stem=stem)


def metrowerks(game: Game, version: str, name: str) -> list[str]:
    """One of the original compiler's programs, after wibo where that runs it."""
    return [path_of(game, path) for path in metrowerks_command(game.toolchain / "mwccarm" / version / name)]


def path_of(game: Game, file: Path) -> str:
    """A path as it is written in build.ninja: from the game's folder on."""
    return Path(os.path.relpath(file, game.root)).as_posix()


def unpacked_config(game: Game) -> str:
    """The file that says the ROM is unpacked. A step that reads something of the ROM names it as an input."""
    return path_of(game, game.unpacked_rom / "config.yaml")


def quote(argument: str) -> str:
    """An argument as it must stand in build.ninja, which runs commands through a shell everywhere but on Windows."""
    quoted = subprocess.list2cmdline([argument]) if sys.platform == "win32" else shlex.quote(argument)
    return quoted.replace("$", "$$")
