"""What a mod is made of: its folder and `mod.json`. docs/mods.md describes both.

`mod.json` belongs to other programs as well, such as an editor of the game's data. Kiloflop leaves alone what it
doesn't know.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from kiloflop.errors import UserError
from kiloflop.game import FixedAddress

DESCRIPTION = "mod.json"
MAIN_PROGRAM = "arm9"                           # the folder for it. The others are called like their module
SECOND_CPU = "arm7"
MODULE_FOLDER = re.compile(rf"{MAIN_PROGRAM}|itcm|ov\d{{3}}|{SECOND_CPU}")
SOURCES = (".c", ".cpp", ".s")
GCC = "gcc"                                     # a switch that every mod has. --gcc turns it on


@dataclass(frozen=True)
class Switch:
    """A part of a mod that can be on or off."""
    name: str
    sources: tuple[str, ...]                    # patterns such as "*/perf*", for paths like arm9/perf_box.cpp
    needs: tuple[str, ...]                      # switches that come on with it
    macro: str                                  # defined while it is on
    fast_memory: str | None                     # a file that lists functions for the ITCM
    code_order: str | None                      # one with the order for the builds that have the switch


@dataclass(frozen=True)
class Source:
    mod: str
    path: Path
    module: str                                 # as dsd names it: main, itcm, ov002, or arm7. "" for a wrong folder
    name: str                                   # its path among the mod's sources: arm9/menus.cpp

    def __str__(self) -> str:
        return f"{self.mod}: {self.name}"


@dataclass(frozen=True)
class Mod:
    name: str
    folder: Path
    decomp: str                                 # the commit of the game's source it was written for, or ""
    sources: tuple[Source, ...]                 # those that take part, without the ones for the second CPU
    second_cpu: tuple[Source, ...]
    second_cpu_block: str                       # the block of the second CPU's memory that takes them
    include: Path
    macros: tuple[str, ...]
    extra_flags: tuple[str, ...]
    fast_memory: tuple[str, ...]                # functions for the ITCM, the most important first
    code_order: tuple[str, ...]                 # functions of the main program that lie one after another
    overlays_after: str | None                  # the module its own overlays go after
    patches: tuple[str, ...]                    # the game's files it changes
    fixed_addresses: tuple[FixedAddress, ...]   # numbers that only look like an address, or have to be one


def read_mods(folders: list[Path], extra: set[str], without: set[str], only: set[str] | None,
              with_gcc: bool = False) -> list[Mod]:
    """The mods, with their usual switches and those of `extra`, but not those of `without`. With `only`, they have
    just the sources of these names, and no switches but `extra`. `with_gcc` turns the switch GCC on."""
    if GCC in extra | without:
        raise UserError(f'The switch "{GCC}" is on with --gcc and off without.',
                        "Take it out of --with and --without.")
    settings = {folder: read_description(folder) for folder in folders}
    switches = {name: switch for folder in folders for name, switch in read_switches(settings[folder]).items()}
    on = set() if only is not None else {name for each in settings.values() for name in each.get("build_switches", ())}
    if GCC in on:
        raise UserError(f'"build_switches" can\'t have "{GCC}": it is on with --gcc and off without.',
                        f"Take it out of {DESCRIPTION}.")
    for name in extra | without:
        if name not in switches:
            raise UserError(f'No mod has a switch "{name}".', f"There are: {', '.join(sorted(switches)) or 'none'}.")
    on = with_needs((on - without) | extra | ({GCC} if with_gcc else set()), switches)
    if GCC in on and not with_gcc:
        for_gcc = sorted(name for name in on - {GCC} if GCC in with_needs({name}, switches))
        raise UserError(f"Only a build in which GCC compiles the game can have {', '.join(for_gcc)}.", "Add --gcc.")
    if refused := on & without:
        raise UserError(f"{', '.join(sorted(refused))} can't be off: another switch needs it.")
    macros = tuple(macro_of(name) if name == GCC or name not in switches else switches[name].macro
                   for name in sorted(on))
    mods = [read_mod(folder, settings[folder], on, macros, only) for folder in folders]
    names = [mod.name for mod in mods]
    if twice := {name for name in names if names.count(name) > 1}:
        raise UserError(f"Two mods have the id {', '.join(twice)}.", f"Change one in its {DESCRIPTION}.")
    missing = (only or set()) - {source.path.stem for mod in mods for source in (*mod.sources, *mod.second_cpu)}
    if missing:
        raise UserError(f"No mod has a source called {', '.join(sorted(missing))}.", "Correct --only.")
    return mods


def read_description(folder: Path) -> dict:
    path = folder / DESCRIPTION
    if not path.is_file():
        raise UserError(f"{folder} is not a mod: it has no {DESCRIPTION}.",
                        f'The smallest one is {{"id": "{folder.resolve().name}"}}. docs/mods.md says what else it can '
                        "have.")
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise UserError(f"{path} is not valid JSON: {error}") from None
    if not isinstance(settings, dict) or "id" not in settings:
        raise UserError(f'{path} has no "id".', "Give the mod a short name of its own.")
    return settings


def read_switches(settings: dict) -> dict[str, Switch]:
    return {name: Switch(name, tuple(each.get("sources", ())), tuple(each.get("needs", ())),
                         each.get("macro", macro_of(name)), each.get("fast_memory"),
                         each.get("code_order"))
            for name, each in settings.get("switches", {}).items()}


def macro_of(switch: str) -> str:
    return f"MOD_{switch.upper().replace('-', '_')}"


def with_needs(on: set[str], switches: dict[str, Switch]) -> set[str]:
    waiting, found = list(on), set()
    while waiting:
        name = waiting.pop()
        if name not in found:
            found.add(name)
            waiting += switches[name].needs if name in switches else ()
    return found


def read_mod(folder: Path, settings: dict, on: set[str], macros: tuple[str, ...], only: set[str] | None) -> Mod:
    name = settings["id"]
    source_folder = folder / settings.get("src", "code/src")
    own = read_switches(settings)

    def takes_part(source: Source) -> bool:
        if any(is_left_out(source, rule, on) for rule in settings.get("leave_out", ())):
            return False
        if only is not None:
            return source.path.stem in only
        return all(switch.name in on for switch in own.values() if matches(source, switch.sources))

    found = [source for source in find_sources(name, source_folder) if takes_part(source)]
    if misplaced := [str(source) for source in found if not source.module]:
        raise UserError("These sources are not in the folder of a module, so their code has no place in the ROM:\n  "
                        + "\n  ".join(misplaced), f"Put them in {MAIN_PROGRAM}/, itcm/, {SECOND_CPU}/ or an overlay's "
                        "folder such as ov002/, and not in a folder inside those.")
    lists = [settings.get("fast_memory"), *(switch.fast_memory for switch in own.values() if switch.name in on)]
    orders = [settings.get("code_order"), *(switch.code_order for switch in own.values() if switch.name in on)]
    order = next((each for each in reversed(orders) if each), None)     # one was made for one kind of build
    patches = folder / "code/patches"
    return Mod(name, folder, settings.get("decomp", ""),
               tuple(source for source in found if source.module != SECOND_CPU),
               tuple(source for source in found if source.module == SECOND_CPU), settings.get("arm7_block", "WRAM"),
               folder / settings.get("include", "code/include"), macros, tuple(settings.get("extra_flags", ())),
               tuple(line for each in lists if each for line in read_list(folder / each)),
               tuple(read_list(folder / order)) if order else (),
               settings.get("overlays_after"),
               tuple(sorted(path.relative_to(patches).as_posix().removesuffix(".patch")
                            for path in patches.rglob("*.patch"))),
               tuple(read_fixed_address(folder, each) for each in settings.get("fixed_addresses", ())))


def read_fixed_address(folder: Path, row: dict) -> FixedAddress:
    try:
        return FixedAddress(row["in"], int(row["address"], 16), row["reason"])
    except (KeyError, TypeError, ValueError):
        raise UserError(f'{folder / DESCRIPTION}: "fixed_addresses" has {json.dumps(row)}.',
                        'Each needs "in", "address" and "reason", as in {"in": "code/src/arm9/hens.cpp", '
                        '"address": "0x02123456", "reason": "A color."}.') from None


def find_sources(mod: str, folder: Path) -> list[Source]:
    """All sources, also those that are in the wrong folder. When `folder` is the whole mod (`"src": "."`), what is
    outside the modules' folders is something else."""
    is_whole_mod = (folder / DESCRIPTION).is_file()
    found = []
    for path in sorted([*folder.glob("*"), *folder.glob("*/**/*")]):
        if path.suffix not in SOURCES or not path.is_file():
            continue
        name = path.relative_to(folder).as_posix()
        module = name.rpartition("/")[0]
        if not MODULE_FOLDER.fullmatch(module):
            if is_whole_mod and not MODULE_FOLDER.fullmatch(name.split("/")[0]):
                continue
            module = ""
        elif module == SECOND_CPU and path.suffix == ".cpp":
            raise UserError(f"{path} is C++, and the second CPU's sources are C.", "Call it .c.")
        elif module != SECOND_CPU and path.suffix == ".c":
            raise UserError(f"{path} is C, and a mod's sources are C++.", "Call it .cpp.")
        found.append(Source(mod, path.resolve(), "main" if module == MAIN_PROGRAM else module, name))
    return found


def matches(source: Source, patterns: tuple[str, ...] | list[str]) -> bool:
    return any(fnmatchcase(source.name, pattern) for pattern in patterns)


def is_left_out(source: Source, rule: dict, on: set[str]) -> bool:
    """A rule without `with` always applies. With it, the rule applies while that switch is on."""
    return matches(source, rule["sources"]) and ("with" not in rule or rule["with"] in on)


def read_list(path: Path) -> list[str]:
    """One name a line. What follows a # is a remark."""
    if not path.is_file():
        raise UserError(f"{path} does not exist, but {DESCRIPTION} names it.")
    lines = (line.split("#")[0].strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line]
