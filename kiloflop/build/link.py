"""Step 6 of the build: join all objects into the game's modules.

The original linker writes each module to `build/link/build/` and the whole program to `build/link/game.elf`. Its map,
`game.elf.xMAP`, lists everything in it with the section that each came from, and what was left out.

The linker's time grows with the square of the number of objects. A game in the middle of its decompilation has
thousands, and it would take half a minute for them. So this step first packs 200 at a time into one, which takes a
second. In a pack, each section has the name of its object behind its own, and the linker script says the same:

    chicken@02081234.o(.text)       becomes     3.o(.text.chicken@02081234)
"""
from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path

from kiloflop.errors import UserError, run
from kiloflop.formats.elf import Binding, ObjectFile, Section, Symbol, write_object
from kiloflop.game import GAME_FILE, Game
from kiloflop.tools import run_metrowerks, write_object_list

PACK = 200                              # objects in one
PLACED = (".text", ".rodata", ".data", ".bss")      # the script places these object by object
# fit.py has left out what the game doesn't have. By itself, the linker would leave out what nothing seems to use, such
# as an overlay that no other module calls.
KEEP_EVERYTHING = "-nodead"


def pack(folder: Path, packs: Path) -> None:
    """Write the packs, and a script and a list of objects that use them."""
    shutil.rmtree(packs, ignore_errors=True)
    packs.mkdir()
    names, packed, waiting, new_places = [], set(), {}, {}

    def write_waiting() -> None:
        if waiting:
            name = f"{len(names)}.o"
            new_places.update(write_pack(waiting, packs / name))
            names.append(f"{packs.name}/{name}")
            waiting.clear()

    alone, defined = [], set()
    for path in (folder / "objects.txt").read_text(encoding="utf-8").splitlines():
        each = ObjectFile.read(folder / path)
        global_names = {symbol.name for symbol in each.symbols if symbol.section and symbol.binding != Binding.LOCAL}
        if can_be_packed(each) and not global_names & defined:      # of two with the same name, the linker takes one
            defined |= global_names
            waiting[Path(path).name] = each
            packed.add(Path(path).name)
            if len(waiting) == PACK:
                write_waiting()
        else:
            alone.append(path)
    write_waiting()

    script = (folder / "arm9.lcf").read_text(encoding="utf-8")

    def new_place(place: re.Match) -> str:
        if place[1] in packed:              # it may lack a section that delinks.txt says it has. compare.py says which
            return new_places.get(place[0], "")
        return place[0]

    script = re.sub(r"(\S+\.o)\((\S+)\)", new_place, script)
    (packs / "arm9.lcf").write_text(script, encoding="utf-8", newline="\n")
    write_object_list(packs / "objects.txt", [*names, *alone])


def can_be_packed(each: ObjectFile) -> bool:
    """Not one with a section that the script asks for by its kind, such as `.ctor`. Not one that defines something
    `weak`: several do, and the linker chooses. And not one where the parts of a section are larger than the section,
    as in some of NitroSDK's assembly: the linker only accepts that in a section called `.text`."""
    return (all(section.name in PLACED for section in each.sections if section.is_loaded)
            and not any(symbol.section and symbol.binding == Binding.WEAK for symbol in each.symbols)
            and all(sum(symbol.size for symbol in each.symbols if symbol.section is section) <= section.size
                    for section in each.sections))


def write_pack(objects: dict[str, ObjectFile], path: Path) -> dict[str, str]:
    """Write one pack. Returns where the script finds the sections: `cow.o(.data)` -> `3.o(.data.cow)`."""
    sections: list[Section] = []
    symbols: list[Symbol] = []
    places = {}
    by_name: dict[str, Symbol] = {}         # what is defined here, or used and defined elsewhere
    for each in objects.values():
        by_name.update({symbol.name: symbol for symbol in each.symbols
                        if symbol.binding != Binding.LOCAL and symbol.section})
    for name, each in objects.items():
        for section in filter(lambda section: section.is_loaded, each.sections):
            old_name, section.name = section.name, f"{section.name}.{Path(name).stem}"
            places[f"{name}({old_name})"] = f"{path.name}({section.name})"
            sections.append(section)
            for relocation in section.relocations:
                if relocation.symbol.binding != Binding.LOCAL:
                    relocation.symbol = by_name.setdefault(relocation.symbol.name, relocation.symbol)
        symbols += [symbol for symbol in each.symbols if symbol.binding == Binding.LOCAL]
    write_object(path, sections, [*symbols, *by_name.values()], next(iter(objects.values())).machine_flags)
    return places


def explain(output: str, start: str) -> str:
    """The linker's errors, with what to do about the most common one. `start` is what the settings call the function
    that the program starts with."""
    output = "\n".join(line for line in output.splitlines() if ": warning:" not in line)
    missing = sorted(set(re.findall(r"Undefined : \"(.+?)\"", output)))
    if start in missing:
        output += (f"\n\nThe program starts with a function that `-m` in the `flags` of [link] in {GAME_FILE} "
                   f"calls {start},\nand symbols.txt has none of that name. Write there what symbols.txt calls it: "
                   "`dsd init` says Entry.")
    elif missing:
        output += ("\n\nNo file defines " + ", ".join(missing) + ".\nIf you renamed one, use the same name in the "
                   "source and in symbols.txt.")
    return output


def link(game: Game, folder: Path) -> None:
    """Link what the objects.txt and arm9.lcf of a folder say into its game.elf, and the modules into its build/."""
    pack(folder, folder / "packs")
    (folder / "build").mkdir(exist_ok=True)
    try:
        run_metrowerks(game.toolchain / "mwccarm" / game.linker / "mwldarm.exe",
                       [*game.link_flags, KEEP_EVERYTHING, "-map", "closure,unused", "@packs/objects.txt",
                        "packs/arm9.lcf", "-o", "game.elf"], folder)
    except UserError as failure:
        raise UserError(explain(str(failure), game.start_function)) from None


def main() -> None:
    argparse.ArgumentParser(description="Link the game.").parse_args()
    game = Game.load(Path.cwd())
    link(game, game.build / "link")


if __name__ == "__main__":
    run(main)
