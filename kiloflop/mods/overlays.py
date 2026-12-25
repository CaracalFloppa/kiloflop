"""A mod's own overlays: the folders ov010, ov011 and so on, if the game's last overlay is ov009.

They lie behind an overlay that the mod names, where it leaves room before the game's free memory starts. So their code
takes nothing from the game. The mod has to load them: docs/mods.md says how.
"""
from __future__ import annotations

import re
from pathlib import Path

from kiloflop.errors import UserError
from kiloflop.game import Game
from kiloflop.mods.description import Mod

# In the order they have in the ROM. The start-up code of an overlay runs the functions that are listed in .ctor.
KINDS = ("text", "rodata", "init", "ctor", "data")


def own_overlays(game: Game, mods: list[Mod]) -> list[str]:
    """The names of the mods' overlays, in order."""
    first = overlay_count(game)
    found = sorted({source.module for mod in mods for source in mod.sources
                    if source.module.startswith("ov") and int(source.module[2:]) >= first})
    expected = [f"ov{first + index:03d}" for index in range(len(found))]
    if found != expected:
        raise UserError(f"The mods have the overlays {', '.join(found)}, and the game ends with ov{first - 1:03d}.",
                        f"Number them without a gap: {', '.join(expected)}.")
    return found


def overlay_count(game: Game) -> int:
    return sum(module.name.startswith("ov") for module in game.modules)


def overlay_before(game: Game, mods: list[Mod], own: list[str]) -> str:
    """The game's overlay that the mods' lie behind."""
    named = {mod.overlays_after for mod in mods if any(source.module in own for source in mod.sources)}
    if len(named) != 1 or not named <= {module.name for module in game.modules}:
        raise UserError(f"The mods with overlays of their own ({', '.join(own)}) have to name one overlay of the game "
                        "that these go behind.", 'Write "overlays_after": "ov..." into mod.json, the same in each mod.')
    return named.pop()


def add_overlays(script: str, own: list[str], after: str) -> str:
    """Add them to the linker script, each behind the one before."""
    for name in own:
        mark, before = name.upper(), after.upper()
        memory = f"    {mark} : ORIGIN = AFTER({before}) > build/arm9_{name}.bin\n"
        script = re.sub(rf"^ +{before} : ORIGIN = .*\n", lambda line, new=memory: line[0] + new, script, count=1,
                        flags=re.M)
        script = re.sub(r"^( +(?:SPACE|arena\.MAIN) : ORIGIN = AFTER\(.*)\)$", rf"\1, {mark})", script, flags=re.M)
        lines = [f"    .{name} : {{", "ALIGNALL(4);", ". = ALIGN(32);"]
        for kind in KINDS:
            lines += [f"{mark}_{kind.upper()}_START = .;", f"*(.{kind}.new.{name})",
                      *(["WRITEW(0);"] if kind == "ctor" else []), ". = ALIGN(4);", f"{mark}_{kind.upper()}_END = .;"]
        lines += [". = ALIGN(32);", f"{mark}_BSS_START = .;", f"*(.bss.new.{name})", ". = ALIGN(32);",
                  f"{mark}_BSS_END = .;"]
        section = "\n        ".join(lines) + f"\n    }} > {mark}\n"
        script = script.replace(f"    }} > {before}\n", f"    }} > {before}\n\n{section}", 1)
        after = name
    return script


def check_room(game: Game, own: list[str], addresses: dict[str, int]) -> list[str]:
    """They may not reach further than the game's overlays do. Returns what to tell the user."""
    limit = max(addresses[f"{module.name.upper()}_BSS_END"] for module in game.modules if module.name.startswith("ov"))
    report = []
    for name in own:
        start, end = (addresses[f"{name.upper()}_{place}"] for place in ("TEXT_START", "BSS_END"))
        if end > limit:
            raise UserError(f"The mods' overlay {name} is {end - start:,} bytes, and {end - limit:,} of them don't fit "
                            "before the memory that the game works with.", "Make it smaller, or move code to arm9/.")
        report.append(f"{name}: {end - start:,} bytes, and {limit - end:,} are left behind it")
    return report


def add_to_table(link: Path, own: list[str], addresses: dict[str, int]) -> None:
    """Add them to the ROM's table of overlays, which dsd writes for those that the game has."""
    table = link / "build" / "arm9_overlays.yaml"
    text = table.read_text(encoding="utf-8").rstrip("\n") + "\n"
    for name in own:
        start, bss, end, constructors, constructors_end = (
            addresses[f"{name.upper()}_{place}"]
            for place in ("TEXT_START", "BSS_START", "BSS_END", "CTOR_START", "CTOR_END"))
        number = int(name[2:])
        text += (f"  - id: {number}\n    base_address: {start}\n    code_size: {bss - start}\n"
                 f"    bss_size: {end - bss}\n    ctor_start: {constructors}\n    ctor_end: {constructors_end}\n"
                 f"    file_id: {number}\n    compressed: false\n    signed: false\n    file_name: arm9_{name}.bin\n")
    table.write_text(text, encoding="utf-8", newline="\n")
