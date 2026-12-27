"""`kiloflop diff`: compare a source, one function of it, or every source with the original, in the terminal.

objdiff does the comparing, with the same two objects its window shows: yours as `one_source.py` makes it, and the
original as `split.py` cuts it from the ROM. Both are made for this alone, in a folder that goes away again. So it works
while the game doesn't link, and while `ninja` is running.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from kiloflop.build.one_source import build_source
from kiloflop.build.place import linked_files, write_link_config
from kiloflop.build.split import cut, put_functions_apart
from kiloflop.errors import UserError
from kiloflop.game import Game
from kiloflop.tools import dsd_path, program_path, run_program

CONTEXT = 3                             # how many equal instructions to show around a difference
WIDTH = 46                              # of the original's column


def show_diff(game: Game, source: Path | None, function: str | None) -> None:
    name = source and game.path_inside(source)
    parts = defaultdict(list)
    for file in linked_files(game.modules):
        parts[file.entry.source].append(file.object_path)
    if name and name not in parts:
        raise UserError(f"{name} is not a source of the game: no delinks.txt lists it.")
    if not game.has_rom:
        raise UserError("There is no unpacked ROM to compare with.",
                        f"Run `kiloflop setup PATH` with the path of your own dump of {game.title}.")

    os.chdir(game.root)
    game.build.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=game.build) as folder:
        write_link_config(game, linked_files(game.modules), Path(folder, "config"))
        cut(dsd_path(game.toolchain), Path(folder, "config", "config.yaml"))
        if name is None:
            show_all(game, parts, Path(folder))
            return
        pairs, data = compare(game, name, parts[name], Path(folder))
    if function is None:
        print(summary(name, pairs, data))
    else:
        print("\n\n".join(function_listing(*pair) for pair in chosen(pairs, function, name)))


def show_all(game: Game, parts: dict[str, list[str]], folder: Path) -> None:
    """Only the sources that differ. It fails when there is one, for a program that asks."""
    different = 0
    with ProcessPoolExecutor() as pool:
        results = {source: pool.submit(compare, game, source, objects, folder)
                   for source, objects in sorted(parts.items())}
        for source, result in results.items():
            try:
                pairs, data = result.result()
            except UserError as error:                                  # it doesn't compile
                text = f"{source}:\n{error}"
            else:
                if matches(pairs, data):
                    continue
                text = summary(source, pairs, data)
            print(f"{text}\n", flush=True)
            different += 1
    if different:
        raise UserError(f"{different} of {len(parts)} sources differ from the original.")
    print(f"All {len(parts)} sources match.")


def compare(game: Game, source: str, objects: list[str], folder: Path) -> tuple[list, list[str]]:
    """The functions of a source, as `function_pairs` gives them, and a line for each kind of data that differs.
    `folder` has the originals in delinks/."""
    originals = folder / "delinks"
    pairs, data = [], []
    with TemporaryDirectory(dir=folder) as yours:
        for path in objects:
            put_functions_apart(originals / path)
        build_source(game, source, Path(yours), originals)
        for path in objects:
            result = json.loads(run_program(program_path(game.toolchain, "objdiff-cli"), "diff",
                                            "-1", originals / path, "-2", Path(yours, path),
                                            "--format", "json", "--output", "-"))
            pairs += function_pairs(result)
            data += [f"{shown_percent(section):>7}  data in {section['name']}"
                     for section in result["left"].get("sections", [])
                     if section.get("kind") in ("SECTION_DATA", "SECTION_BSS") and percent(section) < 100]
    return pairs, data


def function_pairs(result: dict) -> list[tuple[dict | None, dict | None]]:
    """The original's functions, each with yours, and then those that only yours has."""
    original, yours = (result[side].get("symbols", []) for side in ("left", "right"))
    pairs = [(symbol, yours[symbol["target_symbol"]] if "target_symbol" in symbol else None)
             for symbol in original if is_function(symbol)]
    return pairs + [(None, symbol) for symbol in yours if is_function(symbol) and "target_symbol" not in symbol]


def is_function(symbol: dict) -> bool:
    """Not the marks such as `$a`, which objdiff counts too."""
    return symbol.get("kind") == "SYMBOL_FUNCTION" and int(symbol.get("size", 0)) > 0 and symbol["name"][:1] != "$"


def differing(pairs: list) -> list:
    return [pair for pair in pairs if None in pair or percent(pair[0]) < 100]


def matches(pairs: list, data: list[str]) -> bool:
    return not differing(pairs) and not data


def summary(name: str, pairs: list, data: list[str]) -> str:
    different = differing(pairs)
    if matches(pairs, data):
        return f"{name} matches: {len(pairs)} functions and all data."
    lines = [f"{name}: {len(pairs) - len(different)} of {len(pairs)} functions match."]
    for original, yours in different:
        what = "  not in yours" if yours is None else "  not in the ROM" if original is None else ""
        if original is None and readable(yours) != yours["name"]:
            what += f": symbols.txt has no {yours['name']}"
        lines.append(f"{shown_percent(original or yours):>7}  {readable(original or yours)}{what}")
    if any(yours is None for _, yours in different):
        lines.append("What is not in yours has another name there, or none: symbols.txt has names as the compiler "
                     "writes them.\nWhile a function has its address for a name, the source needs `extern \"C\"` "
                     "before it.")
    return "\n".join([*lines, *data, f"See one: kiloflop diff {name} FUNCTION"])


def chosen(pairs: list, wanted: str, name: str) -> list:
    """The functions the user means: those of exactly this name, or else all that have it in theirs."""
    names = [{symbol["name"], readable(symbol), readable(symbol).partition("(")[0]}
             for symbol in (original or yours for original, yours in pairs)]
    found = [pair for pair, own in zip(pairs, names, strict=True) if wanted in own]
    found = found or [pair for pair, own in zip(pairs, names, strict=True) if any(wanted in each for each in own)]
    if not found:
        raise UserError(f"{name} has no function with {wanted} in its name. It has:",
                        "\n".join(f"  {readable(original or yours)}" for original, yours in pairs))
    return found


def function_listing(original: dict | None, yours: dict | None) -> str:
    """Both versions side by side, with the places that differ and a few instructions around each. Between the two
    columns, `|` marks another instruction, `<` one that only the ROM has, and `>` one that only yours has."""
    title = readable(original or yours)
    if original is None or yours is None:
        return f"{title} is only in {'the ROM' if yours is None else 'yours'}."
    if percent(original) == 100:
        return f"{title} matches."
    rows = list(zip(original["instructions"], yours["instructions"], strict=True))
    different = [index for index, (left, right) in enumerate(rows) if "diff_kind" in left or "diff_kind" in right]
    lines = [f"{title}   {shown_percent(original)} the same", f"  {'the ROM':<{WIDTH}}  yours"]
    last = -1
    for index in sorted({near for place in different for near in range(place - CONTEXT, place + CONTEXT + 1)}):
        if not 0 <= index < len(rows):
            continue
        if index != last + 1:
            lines.append("  ...")
        left, right = (instruction(row, symbol) for row, symbol in zip(rows[index], (original, yours), strict=True))
        mark = " " if index not in different else ">" if not left else "<" if not right else "|"
        lines.append(f"  {left:<{WIDTH}}{mark} {right}".rstrip())
        last = index
    return "\n".join(lines)


def instruction(row: dict, function: dict) -> str:
    """One instruction, after its distance from the start of the function. Empty where the other side has one more."""
    if "instruction" not in row:
        return ""
    start = int(function.get("address", 0))
    text, target = row["instruction"]["formatted"], row["instruction"].get("branch_dest")
    if target:                                          # it counts from the start of the object
        text = text.replace(f"0x{int(target):x}", f"0x{int(target) - start:x}")
    return f"{int(row['instruction'].get('address', 0)) - start:4x}  {text}"


def readable(symbol: dict) -> str:
    return symbol.get("demangled_name", symbol["name"])


def percent(item: dict) -> float:
    return item.get("match_percent", 0)


def shown_percent(item: dict) -> str:
    """Rounded down: only a real match says 100%."""
    return f"{int(percent(item) * 100) / 100:g}%"
