"""What Kiloflop knows about a game: `kiloflop.toml` and `libraries.toml` in the game's repository.

`Game.find()` reads them from the folder a command runs in, or the nearest one above it. The steps of the build run at
the top of the repository, and use `Game.load()`. Everything that differs from one game to the next is in those two
files or in dsd's own config, never in Kiloflop's code.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import tomllib
from dataclasses import dataclass
from fnmatch import fnmatchcase
from importlib.metadata import version
from pathlib import Path, PurePosixPath

from kiloflop.errors import UserError
from kiloflop.formats.dsd import Module, modules_in
from kiloflop.formats.yamlfile import read_yaml
from kiloflop.settings import GAME_SETTINGS, LIBRARY_SETTINGS, check_settings

GAME_FILE = "kiloflop.toml"
LIBRARIES_FILE = "libraries.toml"
OF_EACH_VERSION = ("title", "rom", "rom_sha1", "dsd_config")     # what a [[version]] has in the place of [game]'s
# Folders in build/ and names for `ninja` that a version can't have.
TAKEN_NAMES = ("arm7", "check", "context", "gcc", "link", "lint", "obj", "objdiff", "plan", "progress", "rom", "shift")


@dataclass(frozen=True)
class CompileRule:
    """How the sources that match a pattern are compiled.

    Rules are tried in order and later ones win: `flags` replaces the flags so far, `extra_flags` adds to them, and a
    missing `compiler` or `original` keeps the one so far.
    """
    files: tuple[str, ...]              # patterns such as "src/lib/msl/*.c", where * also matches folders
    compiler: str | None = None         # a folder of the compiler package, "2.0/sp1p5"
    flags: tuple[str, ...] | None = None
    extra_flags: tuple[str, ...] = ()
    original: str | None = None         # the folder the library's own sources came from
    drop_unused: bool | None = None     # leave out functions and data that the game's config does not name

    def matching_pattern(self, source: str) -> str | None:
        return next((pattern for pattern in self.files if fnmatchcase(source, pattern)), None)

    def original_folder(self, source: str, pattern: str) -> str:
        """The folder that held `source` in its library's own repository, for the headers beside it."""
        below_pattern = source[len(pattern.split("*")[0]):]
        return PurePosixPath(self.original or "", below_pattern).parent.as_posix()


@dataclass(frozen=True)
class CompileSettings:
    """What the rules come to for one source."""
    compiler: str
    flags: list[str]
    drop_unused: bool


def settings_for(source: str, rules: tuple[CompileRule, ...]) -> CompileSettings:
    compiler, flags, drop_unused, original = "", [], False, None
    for rule in rules:
        pattern = rule.matching_pattern(source)
        if pattern is None:
            continue
        added = [*(rule.flags or ()), *rule.extra_flags]
        if rule.original:
            original = rule.original_folder(source, pattern)
        if original:
            added = [flag.replace("{original}", original) for flag in added]
        flags = added if rule.flags is not None else flags + added
        compiler = rule.compiler or compiler
        drop_unused = drop_unused if rule.drop_unused is None else rule.drop_unused
    return CompileSettings(compiler, flags, drop_unused)


@dataclass(frozen=True)
class Library:
    """A library the game was linked with, and where `kiloflop setup` gets its source."""
    name: str                           # its folder in vendor/
    repository: str
    commit: str
    folder: str                         # the part of the repository that is the library, "" for all of it
    sparse: tuple[str, ...]             # which files to fetch, as git's sparse-checkout patterns
    generate: tuple[str, ...]           # a Python script of the library, with its arguments, that writes a header
    sources: Path | None                # how files of the game are made from the library's: see setup/sources.py


@dataclass(frozen=True)
class StartupSection:
    """A section the SDK places in the block right after its start-up code, whichever module its file is in."""
    source: str
    section: str
    label: str | None                   # a name for its address, where code in another module needs one


@dataclass(frozen=True)
class FixedAddress:
    """A number that the `addresses` check takes for an address, and that is right as it is."""
    place: str                          # the function, variable or file that has it
    address: int
    reason: str


@dataclass(frozen=True)
class CheckSettings:
    """What `ninja check` needs to know about the game: see checks/."""
    own_code: tuple[str, ...]           # patterns for the sources and headers the project wrote itself
    names: Path | None                  # the file with what is known about each name in symbols.txt
    words: Path | None                  # words that must not come back
    data_formats: Path | None           # the Python package that reads and writes the game's data files
    count_only: tuple[str, ...]         # the checks that never fail
    fixed_addresses: tuple[FixedAddress, ...]


@dataclass(frozen=True)
class Arm7:
    """How to rebuild the program of the DS's second CPU, which is all Nintendo's code."""
    layout: Path                        # what goes where: see build/arm7.py
    symbols: Path | None                # the names and addresses of what is in it, as dsd writes them
    linker: str
    link_flags: tuple[str, ...]
    irq_stack_size: int
    system_stack_size: int
    compile_rules: tuple[CompileRule, ...]

    def compile_settings(self, source: str) -> CompileSettings:
        return settings_for(source, self.compile_rules)


@dataclass(frozen=True)
class Game:
    root: Path
    name: str                           # short, for file names: "farm"
    title: str
    rom: Path
    rom_sha1: str
    dsd_config: Path
    linker: str
    link_flags: tuple[str, ...]
    irq_stack_size: int                 # what NitroSDK's linker script calls IRQSTACKSIZE and STACKSIZE
    system_stack_size: int
    startup: tuple[StartupSection, ...]
    arm7: Arm7 | None
    compile_rules: tuple[CompileRule, ...]
    exceptions: tuple[CompileRule, ...]     # those of compile_rules from [[exception]] and [[version.build]]
    libraries: tuple[Library, ...]          # those with a public source
    checks: CheckSettings
    gcc_fast_copy: bool                     # whether Kiloflop's memcpy takes the place of the game's in a GCC build
    memory_for_mods: int | None             # how much of the memory it takes from while it runs the game can spare
    version: str = ""                       # the name of its [[version]] table, "" for the one that [game] describes
    other_versions: tuple[str, ...] = ()    # the names of all [[version]] tables

    @classmethod
    def find(cls) -> Game:
        """The game around the current folder, if this is the version of Kiloflop it asks for."""
        folder = Path.cwd()
        for root in (folder, *folder.parents):
            if (root / GAME_FILE).is_file():
                check_version(root / "requirements.txt")
                return cls.load(root)
        raise UserError(f"No {GAME_FILE} in {folder} or any folder above it.", "Run this in a game's repository.")

    @classmethod
    def load(cls, root: Path, version: str = "") -> Game:
        root = root.resolve()                   # Windows can say C:\Users\RUNNER~1 for a folder with a longer name
        settings = read_toml(root / GAME_FILE)
        check_settings(settings, GAME_SETTINGS, GAME_FILE)
        other_versions = version_names(settings)
        version_rules = []
        if version:
            version_rules = table_of_version(settings, version).get("build", [])
            settings = settings_of_version(settings, version)
        libraries = read_toml(root / LIBRARIES_FILE) if (root / LIBRARIES_FILE).is_file() else {}
        check_settings(libraries, LIBRARY_SETTINGS, LIBRARIES_FILE)
        flag_sets = settings.get("flags", {})

        def rule(table: dict, drop_unused: bool | None = None) -> CompileRule:
            flags = expand_flags(table["flags"], flag_sets) if "flags" in table else None
            return CompileRule(tuple(table["files"]), table.get("compiler"), flags,
                               expand_flags(table.get("extra_flags", []), flag_sets), table.get("original"),
                               table.get("drop_unused", drop_unused))

        try:
            game, link = settings["game"], settings["link"]
            rules = [rule({"files": ["*"], **settings["compile"]})]
            rules += [rule(table, drop_unused=True) for library in libraries.get("library", ())
                      for table in library.get("build", ())]
            exceptions = [rule(table) for table in (*settings.get("exception", ()), *version_rules)]
            arm7 = settings.get("arm7")
            checks = settings.get("checks", {})
            return cls(
                root=root, name=game["name"], title=game["title"], rom=root / game["rom"], rom_sha1=game["rom_sha1"],
                dsd_config=root / game["dsd_config"], linker=link["linker"], link_flags=tuple(link["flags"]),
                irq_stack_size=link["irq_stack_size"], system_stack_size=link["system_stack_size"],
                startup=tuple(StartupSection(row["source"], row["section"], row.get("label"))
                              for row in link.get("startup", ())),
                arm7=arm7 and Arm7(root / arm7["layout"], root / arm7["symbols"] if "symbols" in arm7 else None,
                                   arm7["linker"], tuple(arm7["link_flags"]),
                                   arm7["irq_stack_size"], arm7["system_stack_size"],
                                   tuple(rule(table) for table in arm7["build"])),
                compile_rules=(*rules, *exceptions), exceptions=tuple(exceptions),
                libraries=tuple(Library(row["name"], row["repository"], row["commit"], row.get("folder", ""),
                                        tuple(row.get("sparse", ())), tuple(row.get("generate", ())),
                                        root / row["sources"] if "sources" in row else None)
                                for row in libraries.get("library", ()) if "repository" in row),
                checks=CheckSettings(tuple(checks.get("own_code", ("src/*",))),
                                     *(root / checks[key] if key in checks else None
                                       for key in ("names", "words", "data_formats")),
                                     count_only=tuple(checks.get("count_only", ())),
                                     fixed_addresses=tuple(FixedAddress(row["in"], row["address"], row["reason"])
                                                           for row in checks.get("fixed_address", ()))),
                gcc_fast_copy=settings.get("gcc", {}).get("fast_copy", True),
                memory_for_mods=settings.get("mods", {}).get("memory_to_spare"),
                version=version, other_versions=other_versions)
        except KeyError as missing:
            raise UserError(f"{GAME_FILE} or {LIBRARIES_FILE} lacks the setting {missing}.",
                            "Kiloflop's docs/config.md describes every setting.") from None

    def in_version(self, name: str) -> Game:
        """The same game in another of its versions."""
        return self if name == self.version else Game.load(self.root, name)

    @property
    def versions(self) -> list[Game]:
        """The game in each of its versions, the one that [game] describes first."""
        return [self.in_version(name) for name in ("", *self.other_versions)]

    def path_inside(self, path: Path) -> str:
        """A path the user typed, relative to the game's folder and with forward slashes, as the config has it."""
        absolute = Path(os.path.abspath(path))
        if not absolute.is_relative_to(self.root):
            absolute = absolute.resolve()               # the root is without links and short names, too
        if not absolute.is_relative_to(self.root):
            raise UserError(f"{path} is not inside {self.root}.")
        return absolute.relative_to(self.root).as_posix()

    def read_dsd_config(self) -> dict:
        if not self.dsd_config.is_file():
            raise UserError(f"{self.dsd_config} does not exist: dsd has not described this game yet.",
                            f"For a new game, go on with step 3 of Kiloflop's docs/start.md. If the file is somewhere "
                            f"else, correct `dsd_config` in {GAME_FILE}.")
        return read_yaml(self.dsd_config)

    @property
    def modules(self) -> list[Module]:
        return modules_in(self.read_dsd_config(), self.dsd_config.parent)

    def read_rom(self, dump: Path | None = None) -> bytes:
        """The original ROM, from the game's folder or from another file, if it is the right one."""
        dump = dump or self.rom
        if not dump.is_file():
            raise UserError(f"There is no ROM at {dump}.",
                            f"Run `kiloflop setup PATH` with the path of your own dump of {self.title}.")
        contents = dump.read_bytes()
        if (sha1 := hashlib.sha1(contents).hexdigest()) != self.rom_sha1:
            raise UserError(f"{dump} is not the ROM this project was made from.\n"
                            f"  SHA-1 wanted: {self.rom_sha1}\n  SHA-1 found:  {sha1}",
                            f"You need {self.title}, dumped from the cartridge. Yours may be another region or "
                            "release, or a changed, trimmed or zipped copy.")
        return contents

    @property
    def unpacked_rom(self) -> Path:
        """The folder dsd unpacked the ROM into."""
        location = self.read_dsd_config()["rom_config"]
        return Path(os.path.normpath(self.dsd_config.parent / location)).parent

    @property
    def original_arm7(self) -> Path:
        return self.unpacked_rom / "arm7" / "arm7.bin"

    @property
    def has_rom(self) -> bool:
        """Whether setup has unpacked the ROM. Without one, the game can't be linked, but much can still be checked."""
        return (self.unpacked_rom / "config.yaml").is_file()

    @property
    def start_function(self) -> str:
        """The function that the program starts with, which the linker's option `-m` names."""
        return next((name for flag, name in zip(self.link_flags, self.link_flags[1:], strict=False)
                     if flag in ("-m", "-main")), "__startup")

    @property
    def build(self) -> Path:
        return self.root / "build" / self.version

    @property
    def toolchain(self) -> Path:
        return self.root / "toolchain"

    def compile_settings(self, source: str) -> CompileSettings:
        return settings_for(source, self.compile_rules)

    def is_own_code(self, path: str) -> bool:
        """Whether a source or header is the game's own, and not a library's."""
        return any(fnmatchcase(path, pattern) for pattern in self.checks.own_code)


def version_names(settings: dict) -> tuple[str, ...]:
    tables = settings.get("version", ())
    if missing := next((key for table in tables for key in ("name", *OF_EACH_VERSION) if key not in table), None):
        raise UserError(f"A [[version]] in {GAME_FILE} lacks the setting '{missing}'.",
                        "Kiloflop's docs/config.md describes every setting.")
    names = tuple(table["name"] for table in tables)
    for name in names:
        if not re.fullmatch(r"[a-z0-9_.]*[a-z0-9_]", name) or name in TAKEN_NAMES or names.count(name) > 1:
            raise UserError(f'A [[version]] in {GAME_FILE} can\'t have the name "{name}".',
                            "Take small letters and digits, such as rev1. Every version needs a name of its own, and "
                            f"these have a meaning already: {', '.join(TAKEN_NAMES)}.")
    return names


def table_of_version(settings: dict, name: str) -> dict:
    table = next((table for table in settings.get("version", ()) if table["name"] == name), None)
    if table is None:
        raise UserError(f"The game has no version {name}.", f"A [[version]] table in {GAME_FILE} makes one.")
    return table


def settings_of_version(settings: dict, name: str) -> dict:
    """The settings of kiloflop.toml, with those of a [[version]] in the place of the ones it replaces."""
    table = table_of_version(settings, name)
    flag_sets = settings.get("flags", {})
    if unknown := [key for key in table.get("flags", {}) if key not in flag_sets]:
        raise UserError(f'The version {name} replaces the flags "{unknown[0]}", but [flags] in {GAME_FILE} does not '
                        "list them.", "Add the list there, with what the first version has.")
    own = {key: table[key] for key in OF_EACH_VERSION}
    compiler = {"compiler": table["compiler"]} if "compiler" in table else {}
    return {**settings, "game": {**settings["game"], **own, "name": f"{settings['game']['name']}-{name}"},
            "flags": {**flag_sets, **table.get("flags", {})}, "compile": {**settings["compile"], **compiler}}


def load_for_step(arguments: argparse.ArgumentParser) -> tuple[Game, argparse.Namespace]:
    """What a step of the build starts with: the game, in the version that the step is for, and its own arguments."""
    arguments.add_argument("--version", default="", help="the name of a [[version]] in the game's config")
    options = arguments.parse_args()
    return Game.load(Path.cwd(), options.version), options


def check_version(requirements: Path) -> None:
    line = re.search(r"^kiloflop\b.*?(?:==|kiloflop-)(\d[\w.]*?)(?:-py3|\s|$)",
                     requirements.read_text(encoding="utf-8") if requirements.is_file() else "", re.M)
    if line and line[1] != version("kiloflop"):
        raise UserError(f"This checkout needs Kiloflop {line[1]}, but this is {version('kiloflop')}.",
                        "Run: pip install -r requirements.txt")


def read_toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        raise UserError(f"{path.name} is not valid TOML: {error}") from None


def expand_flags(flags: list[str], flag_sets: dict[str, list[str]]) -> tuple[str, ...]:
    """Replace each "@name" with the flags `[flags]` lists under that name."""
    expanded: list[str] = []
    for flag in flags:
        if not flag.startswith("@"):
            expanded.append(flag)
        elif flag[1:] in flag_sets:
            expanded += expand_flags(flag_sets[flag[1:]], flag_sets)
        else:
            raise UserError(f'The flags "{flag}" are used, but [flags] in {GAME_FILE} does not list them.')
    return tuple(expanded)
