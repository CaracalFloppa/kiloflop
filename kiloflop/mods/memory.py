"""Say where a mod's code and data go.

The game's linker script has a place for new things at the end of each kind of section of each module, such as
`*(.data.new.ov002)`: see build/script.py. So a section goes somewhere by taking that name.

With the original's layout (`--hybrid`), nothing in the game may move. Then everything new goes into a block of its own
behind all modules, which the start-up code copies there from the ROM, as it does with the fast memories. The game's
free memory starts behind that block.
"""
from __future__ import annotations

import re
from pathlib import Path

from kiloflop.errors import UserError
from kiloflop.formats.elf import (
    SHF_ALLOC,
    SHF_EXECUTE,
    SHF_WRITE,
    SHT_NOBITS,
    SHT_PROGBITS,
    Binding,
    ObjectFile,
    Section,
    Symbol,
    SymbolKind,
)
from kiloflop.formats.yamlfile import Tagged, read_yaml, write_yaml
from kiloflop.gcc.original import original_name
from kiloflop.mods.description import Mod
from kiloflop.mods.objects import Program, defined_in

BLOCK = "mod"                                   # the block behind all modules
CONSTRUCTORS = (".init", ".ctor")               # functions that make variables, and the list of them
FAST_CODE = ".text.new.itcm"
ORDERED_CODE = ".text.ordered"                  # and the function's number in the mods' lists
FAST_MEMORY = 0x8000                            # the ITCM's size
FAST_MEMORY_SPARE = 64                          # for alignment
# A cache looks for an address in one of its sets, and which one depends on the address within a part of this size: 2 KB
# for code, 1 KB for data. If the game's code moves by a multiple of it, no two parts of the game that had a set each
# have to share one now. That can cost a frame.
CACHE_PART = 0x800
CACHE_LINE = 32                                 # what a cache reads at a time


def place_mods(program: Program, script: str, blocked: list[str]) -> None:
    """Give every section of the mods its place. What is for the modules in `blocked` goes to the block."""
    for source, made in program.mods.items():
        module = BLOCK if source.module in blocked else source.module
        if f"*(.text.new.{module})" not in script:
            raise UserError(f"{source}: the game has no module {module} that code can go to.",
                            "The folder of a source is its module: arm9 for the main program, itcm, or an overlay.")
        for section in made.sections:
            if not section.is_loaded:
                continue
            kind = next((each for each in CONSTRUCTORS if section.name.startswith(each)), original_name(section))
            if kind in CONSTRUCTORS and f"*({kind}.new.{module})" not in script:
                raise UserError(f"{source} has a variable with a constructor that has to run before the game starts. "
                                "The game's list of those can't grow.",
                                "Make the variable in the function that needs it first, as a `static` there.")
            section.name = place_for(kind, module, script)


def place_for(kind: str, module: str, script: str) -> str:
    """The nearest thing a module has to a kind of section. Only .bss, which isn't in the ROM, has to be its own."""
    for each in (kind, ".data", ".rodata", ".text") if kind != ".bss" else (kind,):
        if f"*({each}.new.{module})" in script:
            return f"{each}.new.{module}"
    raise UserError(f"The module {module} has no place for {kind}.")


def used_sections(made: ObjectFile) -> list[Section]:
    return [section for section in made.sections if section.is_loaded and section.size]


# ------------------------------------------------------------------------------------------------------ the main memory

def check_memory(program: Program, taken: int, to_spare: int | None) -> list[str]:
    """What the game takes memory from while it runs starts behind its modules, so what the mods add to them is gone
    from there. `taken` is how much later it starts. Returns what to tell the user."""
    sizes: dict[str, int] = {}
    for source, made in program.mods.items():
        sizes[source.mod] = sizes.get(source.mod, 0) + sum(rounded(section.size) for section in used_sections(made)
                                                           if section.name != FAST_CODE)
    report = [f"{mod}: {size:,} bytes of code and data" for mod, size in sizes.items()]
    if taken < 0:                           # GCC's code can be smaller than the original compiler's
        return [*report, f"The game has {-taken:,} bytes more memory to work with"]
    report.append(f"The game has {taken:,} bytes less memory to work with"
                  + (f", of {to_spare:,} that it can spare" if to_spare is not None else ""))
    if to_spare is not None and taken > to_spare:
        raise UserError("\n".join(report), f"That is {taken - to_spare:,} bytes too much. Leave a mod or a switch out.")
    return report


# ------------------------------------------------------------------------------------------------------ the fast memory

def fill_fast_memory(program: Program, mods: list[Mod], used: int) -> list[str]:
    """Move the functions that the mods' lists name into the ITCM, in the lists' order, while they fit. `used` is how
    much of it the game has filled. Returns what to tell the user."""
    free = FAST_MEMORY - FAST_MEMORY_SPARE - used - sum(
        rounded(section.size) for made in program.mods.values() for section in made.sections
        if section.name == FAST_CODE)
    if free < 0:
        raise UserError(f"The mods' code in itcm/ is {-free} bytes too large for the fast memory.",
                        "Move some of it to arm9/.")
    report = []
    for mod in mods:
        moved, left_out = 0, []
        for name in mod.fast_memory:
            made, function = find_function(program, name, mod)
            sections = [section for section in with_own_helpers(made, function.section)
                        if section.name != FAST_CODE]
            size = sum(rounded(section.size) for section in sections)
            if size > free:
                left_out.append(f"{name} ({size})")
                continue
            free -= size
            moved += size
            for section in sections:
                section.name = FAST_CODE
        if mod.fast_memory:
            report.append(f"{mod.name}: {len(mod.fast_memory) - len(left_out)} of {len(mod.fast_memory)} listed "
                          f"functions are in the fast memory, {moved} bytes"
                          + (f". These did not fit: {', '.join(left_out)}" if left_out else ""))
    if report:
        report.append(f"{free} bytes of the fast memory are left")
    return report


def find_function(program: Program, name: str, mod: Mod) -> tuple[ObjectFile, Symbol]:
    """A function's object, which counts as changed from now on."""
    name = program.wrapped.get(name, name)
    if own := program.owner_of(name):
        return program.mods[own[0]], own[1]
    for each in program.game:
        for symbol in defined_in(each.contents):
            if symbol.name == name and symbol.section.name.startswith(".text"):
                if each.module not in ("main", "itcm"):
                    raise UserError(f"{mod.name} lists {name} for the fast memory, but it is in the overlay "
                                    f"{each.module}.", "Only functions of the main program can go there.")
                each.changed = True
                return each.contents, symbol
    raise UserError(f"{mod.name} lists {name} for the fast memory, but neither the game nor a mod has such a function.",
                    "It may have another name now. Correct the list.")


def with_own_helpers(made: ObjectFile, section: Section) -> list[Section]:
    """A function's section, and those of the `static` functions it calls, directly or not."""
    shared = {symbol.section for symbol in made.symbols
              if symbol.kind == SymbolKind.FUNCTION and symbol.binding != Binding.LOCAL}
    found, waiting = {section}, [section]
    while waiting:
        for relocation in waiting.pop().relocations:
            target = relocation.symbol.section
            if (target and target not in found | shared and target.flags & SHF_EXECUTE
                    and relocation.symbol.binding == Binding.LOCAL):
                found.add(target)
                waiting.append(target)
    return [each for each in made.sections if each in found]


def rounded(size: int, multiple: int = 4) -> int:
    return (size + multiple - 1) // multiple * multiple


# ---------------------------------------------------------------------------------------------------------- the cache

def order_code(program: Program, mods: list[Mod], script: str, in_fast_memory: set[str]) -> tuple[str, list[str]]:
    """Put the functions of the mods' lists one after another, in front of what the mods add to the main program. What
    is in a fast memory stays there: the mods' lists for it have been used already, and `in_fast_memory` are the
    game's own functions. Returns the linker script with places for them, and what to tell the user."""
    names = list(dict.fromkeys(name for mod in mods for name in mod.code_order if name not in in_fast_memory))
    if not names:
        return script, []
    place, found = {program.wrapped.get(name, name): number for number, name in enumerate(names)}, set()

    def put_in_order(made: ObjectFile, kind: str) -> bool:
        listed = [symbol for symbol in made.symbols if symbol.name in place and symbol.section
                  and symbol.section.name.startswith(kind) and symbol.section.name != FAST_CODE]
        for symbol in listed:
            if not symbol.section.name.startswith(ORDERED_CODE):        # it has the place of another of its names
                symbol.section.name = f"{ORDERED_CODE}.{place[symbol.name]}"
            found.add(symbol.name)
        return bool(listed)

    mods_code = "*(.text.new.main)"
    for made in program.mods.values():
        put_in_order(made, ".text.new.main")
    for each in program.game:
        if each.module == "main" and each.by_gcc and put_in_order(each.contents, ".text"):
            each.changed = True
    # A function starts at a multiple of 4, whatever its section asks for, so the distances don't depend on that.
    lines = [f". = ALIGN({CACHE_LINE});"]
    for number in range(len(names)):
        lines += [f"*({ORDERED_CODE}.{number})", ". = ALIGN(4);"]
    return (script.replace(mods_code, "\n".join([*lines, mods_code]), 1),
            [f"{len(found)} of {len(names)} functions are in the order of the mods' lists"])


def cache_padding(program: Program, original: list[Symbol], modules: list[str]) -> ObjectFile:
    """An object with nothing in it, that fills what the mods add to each module up to a multiple of CACHE_PART.
    `original` are the symbols of the game without mods. The mods' sections start where its own end, and that decides
    how much is lost between them to alignment."""
    starts, ends = {}, {}
    for made in program.mods.values():
        for section in used_sections(made):
            _, kind, _, module = section.name.split(".")
            if module in modules:
                if section.name not in starts:
                    starts[section.name] = ends[section.name] = end_of(original, module, kind)
                ends[section.name] = rounded(ends[section.name], max(section.alignment, 4)) + section.size
    padding = []
    for name, end in ends.items():
        _, kind, _, module = name.split(".")
        if size := -(rounded(end) - starts[name]) % CACHE_PART:
            in_rom = kind != "bss"
            flags = SHF_ALLOC | {"text": SHF_EXECUTE, "rodata": 0}.get(kind, SHF_WRITE)
            padding.append(Section(name, SHT_PROGBITS if in_rom else SHT_NOBITS, flags, size, 4, bytes(size * in_rom)))
    # The linker leaves out what has no name.
    return ObjectFile(0, padding, [Symbol(f"padding{section.name}", section, 0, section.size, SymbolKind.OBJECT)
                                   for section in padding])


def end_of(original: list[Symbol], module: str, kind: str) -> int:
    """Where the last variable or function of a module's section ends. The script's own mark for the end of .bss is
    not used: it comes after an alignment."""
    mark = f"{'ARM9' if module == 'main' else module.upper()}_{kind.upper()}"
    marks = {symbol.name: symbol.offset for symbol in original}
    if kind != "bss":
        return marks[f"{mark}_END"]
    first, last = marks[f"{mark}_START"], marks[f"{mark}_END"]
    return rounded(max((symbol.offset + symbol.size for symbol in original
                        if first <= symbol.offset < last and symbol.kind == SymbolKind.OBJECT), default=first))


# ----------------------------------------------------------------------------------------------- the block for --hybrid

def add_block(script: str) -> str:
    """Add the block behind all modules to the linker script. What the game takes its memory from starts after it."""
    everything = re.search(r"^ +arena\.MAIN : ORIGIN = AFTER\((.*)\)$", script, re.M)[1]
    name = BLOCK.upper()
    memory = f"    {name} : ORIGIN = AFTER({everything}) > build/{BLOCK}.bin\n"
    script = re.sub(r"^( +(?:SPACE|arena\.MAIN) : ORIGIN = AFTER\(.*)\)$", rf"\1, {name})", script, flags=re.M)
    first = re.search(r"^ +(?:SPACE|arena\.MAIN) : ORIGIN", script, re.M).start()
    script = script[:first] + memory + script[first:]
    lines = [f"    .{BLOCK} : {{", "ALIGNALL(4);", ". = ALIGN(32);"]
    for kind in ("TEXT", "RODATA", "DATA"):
        lines += [f"{name}_{kind}_START = .;", f"*(.{kind.lower()}.new.{BLOCK})", ". = ALIGN(4);",
                  f"{name}_{kind}_END = .;"]
    lines += [". = ALIGN(32);", f"{name}_BSS_START = .;", f"*(.bss.new.{BLOCK})", ". = ALIGN(32);",
              f"{name}_BSS_END = .;"]
    arena = re.search(r"^ +\.arena\.MAIN : \{", script, re.M).start()
    return script[:arena] + "\n        ".join(lines) + f"\n    }} > {name}\n" + script[arena:]


def have_block_loaded(link: Path, addresses: dict[str, int]) -> None:
    """Add the block to the list of what the start-up code copies: dsd writes that list from its ROM config."""
    name, folder = BLOCK.upper(), link / "build"
    start, bss, end = (addresses[f"{name}_{place}"] for place in ("TEXT_START", "BSS_START", "BSS_END"))
    after_fast_memories = 2
    write_yaml(folder / f"{BLOCK}.yaml", {"base_address": start, "code_size": bss - start, "bss_size": end - bss,
                                          "kind": Tagged("!Unknown", str(after_fast_memories))})
    config = folder / "rom_config.yaml"
    entry = {"index": after_fast_memories, "bin": f"{BLOCK}.bin", "config": f"{BLOCK}.yaml"}
    write_yaml(config, read_yaml(config) | {"unknown_autoloads": [entry]})
