"""The text files ds-decomp (dsd) keeps a game's layout in. Its own documentation describes each format in full.

    config.yaml     the game's modules: the main program (`main`), `itcm`, `dtcm` and the overlays (`ov000`, ...)
    delinks.txt     one a module: which addresses belong to which source file
    symbols.txt     one a module: the name and address of each function and variable
    relocs.txt      one a module: which places in it hold the address of something else
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from kiloflop.errors import UserError
from kiloflop.formats.yamlfile import read_yaml


@dataclass(frozen=True)
class Module:
    name: str                           # main, itcm, dtcm, ov000, ...
    binary: Path                        # where the linker writes it
    delinks: Path
    symbols: Path
    relocations: Path                   # relocs.txt: which address refers to which


@dataclass(frozen=True)
class Range:
    """Addresses of one section: from `start` up to, not including, `end`."""
    section: str
    start: int
    end: int


@dataclass(frozen=True)
class DelinkedFile:
    path: str                           # as written, `src/system/sprite@0203e0cc.cpp`
    complete: bool                      # built from source, not taken from the ROM
    ranges: tuple[Range, ...]

    @property
    def source(self) -> str:
        """The file to compile. A source whose code is not in one piece has several entries, told apart by an
        `@address` after the name."""
        return re.sub(r"@[0-9a-f]{8}(\.\w+)$", r"\1", self.path)


AUTOMATIC_NAME = re.compile(r"(func|data)_(ov\d+_)?[0-9a-f]{8}")     # what dsd calls a thing without a name


@dataclass(frozen=True)
class DsdSymbol:
    name: str
    address: int
    size: int | None
    is_function: bool
    is_label: bool                      # a second name, or one for a place inside something else
    scope: str                          # "global", "local" (private to its file) or "weak" (several files have it)
    is_thumb: bool = False


def read_lines(path: Path, expected: re.Pattern[str]) -> str:
    """The text of one of dsd's files, every line of which has the form it should have."""
    text = path.read_text(encoding="utf-8")
    for number, line in enumerate(text.splitlines(), 1):
        if not expected.match(line):
            raise UserError(f"{path}:{number}: this is not a line that dsd writes: {line}",
                            "Correct it. If it is a mark that git left in a merge, finish the merge.")
    return text


def read_modules(config: Path) -> list[Module]:
    """The modules config.yaml lists, in the order the linker places them."""
    files = ("object", "delinks", "symbols", "relocations")
    return [Module(entry["name"], *(config.parent / entry[key] for key in files))
            for entry in module_entries(read_yaml(config))]


def module_entries(config: dict) -> list[dict]:
    """The parts of a config.yaml that are about one module each."""
    return [config["main_module"], *config["autoloads"], *config["overlays"]]


RANGE = re.compile(r"^\s+(\.\S+)\s+start:0x([0-9a-fA-F]+)\s+end:0x([0-9a-fA-F]+)", re.M)
DELINKS_LINE = re.compile(rf"{RANGE.pattern}|^\s+\w+\s*$|^\S+:\s*$|^\s*$")


def read_delinks(path: Path) -> tuple[list[Range], list[DelinkedFile]]:
    """A module's own sections, then the files its addresses are divided between."""
    header, *blocks = re.split(r"^(?=\S+:\s*$)", read_lines(path, DELINKS_LINE), flags=re.M)

    def ranges(text: str) -> tuple[Range, ...]:
        return tuple(Range(section, int(start, 16), int(end, 16)) for section, start, end in RANGE.findall(text))

    files = []
    for block in blocks:
        name, _, body = block.partition("\n")
        files.append(DelinkedFile(name.rstrip()[:-1], bool(re.search(r"^\s+complete\s*$", body, re.M)), ranges(body)))
    return list(ranges(header)), files


SYMBOL_LINE = re.compile(r"^(\S+) kind:(\w+)(?:\(([^)]*)\))? addr:0x([0-9a-fA-F]+)(.*)$|^\s*$", re.M)


def read_symbols(path: Path) -> list[DsdSymbol]:
    symbols = []
    for name, kind, details, address, flags in SYMBOL_LINE.findall(read_lines(path, SYMBOL_LINE)):
        if not name:
            continue
        size = re.search(r"size=0x([0-9a-fA-F]+)", details)
        scope = "local" if " local" in flags else "weak" if " weak" in flags else "global"
        # A label among data has `kind:data(byte[0])`: data of no size.
        symbols.append(DsdSymbol(name, int(address, 16), int(size[1], 16) if size else None, kind == "function",
                                 kind == "label" or details == "byte[0]", scope,
                                 kind == "function" and "thumb" in details))
    return symbols


@dataclass(frozen=True)
class Reference:
    """A place that holds the address of something else, or calls it."""
    address: int
    kind: str                           # "load" for an address, or a kind of call or jump, such as "arm_call"
    target: int
    modules: tuple[str, ...] = ()       # where the target is. It can be several overlays, and none is unknown
    distance: int = 0                   # of the target from the start of the thing that it is a part of


REFERENCE = re.compile(r"^from:(\w+) kind:(\w+) to:(\w+)(?: add:(-?\w+))? module:(\S+)", re.M)
RELOCATIONS_LINE = re.compile(rf"{REFERENCE.pattern}|^from:\w+ kind:link_time_const\(\w+\)|^\s*$")


def read_references(path: Path) -> list[Reference]:
    """All but the few that stand for a number which only the linker knows."""
    return [Reference(int(address, 16), kind, int(target, 16) + int(add or "0", 16), named_modules(modules),
                      int(add or "0", 16))
            for address, kind, target, add, modules in REFERENCE.findall(read_lines(path, RELOCATIONS_LINE))]


def named_modules(text: str) -> tuple[str, ...]:
    """`ov002` and `ov005` for `overlays(2,5)`. The others are written by their names."""
    if numbers := re.fullmatch(r"overlays?\(([\d,]+)\)", text):
        return tuple(f"ov{int(number):03}" for number in numbers[1].split(","))
    return () if text == "none" else (text,)
