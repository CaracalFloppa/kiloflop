"""The linker script for GNU ld: a translation of the one the original linker used, `build/link/arm9.lcf`.

The objects of the libraries keep their order and their modules. What GCC made of the game's own sources comes after
them in each module, because its functions have other sizes and other sections than the original compiler's anyway.
Only what runs at the start stays in its place: one source's variables can need what another's constructor has made.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

FAST_MEMORIES = ("ITCM", "DTCM")
EMPTY_OR_NOTES = "*(.comment .iplt .igot.plt .rel.iplt .v4_bx .vfp11_veneer)"      # nothing here for a DS game
LOADED = (".text", ".rodata", ".data")  # what a module's file holds. Its .bss only has a size

# Functions that GCC calls for arithmetic, and the one in the original compiler's library that takes the same arguments
# and gives the same result. Others are in runtime.s.
ARITHMETIC = {
    "__aeabi_idiv": "_s32_div_f", "__aeabi_idivmod": "_s32_div_f",
    "__aeabi_uidiv": "_u32_div_f", "__aeabi_uidivmod": "_u32_div_f", "__aeabi_lmul": "_ll_mul",
    "__aeabi_fadd": "_fadd", "__aeabi_fsub": "_fsub", "__aeabi_fmul": "_fmul", "__aeabi_fdiv": "_fdiv",
    "__aeabi_dadd": "_dadd", "__aeabi_dsub": "_dsub", "__aeabi_dmul": "_dmul", "__aeabi_ddiv": "_ddiv",
    "__aeabi_i2f": "_fflt", "__aeabi_ui2f": "_ffltu", "__aeabi_f2iz": "_ffix", "__aeabi_f2uiz": "_ffixu",
    "__aeabi_i2d": "_dflt", "__aeabi_ui2d": "_dfltu", "__aeabi_d2iz": "_dfix", "__aeabi_d2uiz": "_dfixu",
    "__aeabi_f2d": "_f2d", "__aeabi_d2f": "_d2f",
    "__aeabi_ul2f": "_ll_uto_f", "__aeabi_l2f": "_ll_sto_f", "__aeabi_d2ulz": "_ll_ufrom_d",
    "__aeabi_fcmpeq": "_feq", "__aeabi_fcmplt": "_fls", "__aeabi_fcmple": "_fleq", "__aeabi_fcmpgt": "_fgr",
    "__aeabi_dcmpeq": "_deq", "__aeabi_dcmplt": "_dls", "__aeabi_dcmple": "_dleq", "__aeabi_dcmpgt": "_dgr",
}


@dataclass(frozen=True)
class OwnObject:
    """What GCC made of one of the game's own sources."""
    path: str
    module: str                         # where it goes, as the script names it: ARM9, OV002
    in_fast_memory: dict[str, list[str]]        # ITCM or DTCM -> the functions and variables that go there instead
    # If the source has an entry in the module's list of static constructors: the original compiler's object that the
    # script names there, and the entry's address in the original game.
    constructors_of: str = ""
    list_address: int = 0


def translate(script: str, objects: dict[str, str], own: list[OwnObject], size_names: list[str],
              second_names: dict[str, str], start: str) -> str:
    """The script. `objects` has the path of every other object by the name the script uses. `size_names` are the
    functions of symbols.txt that take a size: the two compilers write its type, size_t, in different ways.
    `second_names` are other names for a function, each with its first one. The program starts with the function
    `start`."""
    origins = dict(re.findall(r"^ +([\w.]+) : ORIGIN = (.+?)(?: *>.*)?$", script, re.M))
    origins = {region: origin_expression(origin) for region, origin in origins.items()}
    body = script[script.index("SECTIONS {") + len("SECTIONS {"):script.rindex("}")]

    fast, modules, assignments, position = [], [], [], 0
    for block in re.finditer(r"^ +\.[\w.]+ : \{(.*?)\} > ([\w.]+)", body, re.M | re.S):
        contents, region = block.groups()
        assignments += body[position:block.start()].splitlines()
        position = block.end()
        if region.startswith("arena."):         # it only has a name for the place, not anything in it
            name = re.search(r"(\w+) = \.;", contents)[1]
            assignments.append(f"{name} = ALIGN({origins[region]}, 32);")
        else:
            lines = module_lines(region, contents, origins[region], objects, own)
            (fast if region in FAST_MEMORIES else modules).extend(lines)
    assignments += body[position:].splitlines()

    lines = [re.sub(r"ADDR\((\w+)\) \+ SIZEOF\(\1\)", r"end_of_\1", line.strip()) for line in assignments]
    lines = [line.replace("ADDR(SPACE)", origins["SPACE"]) for line in lines if line]
    lines += [f"PROVIDE({name} = {other});" for name, other in ARITHMETIC.items()]
    lines += [f"PROVIDE({name} = {name[:4]}j{name[5:]});" for name in size_names]      # _Znwm is _Znwj to GCC
    lines += [f"PROVIDE({other} = {name});" for other, name in second_names.items()]
    # The first line that matches a section takes it, so the fast memories choose their functions first.
    return "\n".join([f"ENTRY({start})", "SECTIONS {", *fast, *modules, *lines,
                      ".ARM.attributes 0 : { *(.ARM.attributes) }",
                      f"/DISCARD/ : {{ {EMPTY_OR_NOTES} }}", "}"]) + "\n"


def origin_expression(origin: str) -> str:
    """An address, or for `AFTER(ARM9, OV000)` the higher end of those modules."""
    after = re.fullmatch(r"AFTER\((.*)\)", origin.strip())
    if not after:
        return origin.strip()
    first, *others = (f"end_of_{module.strip()}" for module in after[1].split(","))
    expression = first
    for other in others:
        expression = f"MAX({expression}, {other})"
    return expression


def module_lines(module: str, contents: str, origin: str, objects: dict[str, str], own: list[OwnObject]
                 ) -> Iterator[str]:
    """A module as two output sections, `ARM9` and `ARM9_BSS`. The second takes up no space in the module's file."""
    at_start = {each.constructors_of: each for each in own if each.module == module and each.constructors_of}
    yield f"{module} {origin} : {{"
    for line in map(str.strip, contents.splitlines()):
        if line == f"{module}_TEXT_END = .;":           # to dsd, the ITCM's contents end here
            yield from own_sections(module, own, LOADED)
            if module == "ARM9":
                yield "*(.glue_7 .glue_7t)"             # GNU ld's own code for jumps between ARM and Thumb code
            yield from (". = ALIGN(32);", line)
        elif line == f"{module}_BSS_START = .;":
            yield from ("}", f"{module}_BSS (NOLOAD) : {{", line)
        elif line == f"{module}_BSS_END = .;":
            yield from own_sections(module, own, (".bss",))
            yield from (". = ALIGN(32);", line)
        elif line == "WRITEW(0);":                      # the end of the list of static constructors
            # Those of a mod, and of a source for which only GCC needs one.
            yield from (constructors(each) for each in own if each.module == module and not each.constructors_of)
            yield "LONG(0);"
        elif listed := re.fullmatch(r"(\S+\.o)\((\S+)\)", line):
            if listed[2] == ".ctor" and listed[1] in at_start:
                yield constructors(at_start[listed[1]])
            elif listed[1] in objects:
                section = f'"{objects[listed[1]]}"({listed[2]})'
                yield f"KEEP({section})" if listed[2] in (".ctor", ".init") else section
        elif re.fullmatch(r"\*\(\.(init|ctor)\.\S+\)", line):         # of a mod: see mods/overlays.py
            yield f"KEEP({line})"
        elif line == "EXCEPTION":
            yield "*(.exceptix)"
        elif line and not line.startswith("ALIGNALL"):
            yield line
    yield from (f"end_of_{module} = .;", "}")


def constructors(own: OwnObject) -> str:
    return f'KEEP("{own.path}"(.init_array .init_array.*))'


def own_sections(module: str, own: list[OwnObject], kinds: tuple[str, ...]) -> Iterator[str]:
    """GCC puts each function and each variable in a section with its name: `.text._Z4callv`."""
    for each in own:
        if module in FAST_MEMORIES:
            sections = [f"{kind}.{name}" for name in each.in_fast_memory.get(module, []) for kind in kinds]
        else:
            sections = [pattern for kind in kinds for pattern in (kind, f"{kind}.*")] if each.module == module else []
        if sections:
            yield f'"{each.path}"({" ".join(sections)})'


def own_object(path: str, plan: dict) -> OwnObject:
    """Where the parts of a source go, from its plan (build/place.py)."""
    home, in_fast_memory, listed = "ARM9", defaultdict(list), ("", 0)
    for part in reversed(plan["objects"]):
        module = "ARM9" if part["module"] == "main" else part["module"].upper()
        if module in FAST_MEMORIES:
            in_fast_memory[module] += [name for _, name, _ in part["symbols"]]
        else:
            home = module
            listed = next(((PurePosixPath(part["object"]).name, area["start"]) for area in part["ranges"]
                           if area["kind"] == ".ctor"), listed)
    return OwnObject(path, home, dict(in_fast_memory), *listed)
