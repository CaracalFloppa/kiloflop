"""Which settings `kiloflop.toml` and `libraries.toml` can have. docs/config.md says what each one does.

A setting that is misspelled, or a text where a list belongs, would otherwise be a rule that nobody follows.
"""
from __future__ import annotations

from kiloflop.errors import UserError

RULE = {"files": list, "compiler": str, "flags": list, "extra_flags": list, "drop_unused": bool, "original": str,
        "reason": str}
NUMBERS = "a list of numbers, as in `[1, 2]`"
GAME_SETTINGS = {
    "game": {"name": str, "title": str, "rom": str, "rom_sha1": str, "dsd_config": str},
    "flags": {"*": list},                                   # names that the game chooses
    "compile": RULE,
    "exception": [RULE],                                    # a list of tables, each with its own [[exception]]
    "link": {"linker": str, "flags": list, "irq_stack_size": int, "system_stack_size": int,
             "startup": [{"source": str, "section": str, "label": str}]},
    "arm7": {"layout": str, "symbols": str, "linker": str, "link_flags": list, "irq_stack_size": int,
             "system_stack_size": int, "build": [RULE]},
    "checks": {"own_code": list, "names": str, "words": str, "data_formats": str, "count_only": list,
               "fixed_address": [{"in": str, "address": int, "reason": str}]},
    "gcc": {"fast_copy": bool},
    "mods": {"memory_to_spare": int},
    "version": [{"name": str, "title": str, "rom": str, "rom_sha1": str, "dsd_config": str, "flags": {"*": list},
                 "compiler": str, "build": [RULE]}],
    "match": {"header_data": [{"header": str, "words": NUMBERS}]},
}
LIBRARY_SETTINGS = {
    "library": [{"name": str, "repository": str, "commit": str, "folder": str, "sparse": list, "generate": list,
                 "sources": str, "build": [RULE]}],
}
KINDS = {NUMBERS: NUMBERS, list: 'a list of texts, as in `["..."]`', str: 'a text, as in `"..."`',
         int: "a number, without quotes", bool: "`true` or `false`"}


def check_settings(found: dict, known: dict, file: str, table: str = "") -> None:
    """Stop at a setting that is not in `known`, or that is of another kind."""
    for key, value in found.items():
        place = f"[{table}] in {file}" if table else file
        kind = known.get(key, known.get("*"))
        if kind is None:
            raise UserError(f"{place} has the setting `{key}`, which Kiloflop doesn't know.",
                            f"There are: {', '.join(known)}. Kiloflop's docs/config.md describes them.")
        inner = f"{table}.{key}" if table else key
        if isinstance(kind, dict) and isinstance(value, dict):
            check_settings(value, kind, file, inner)
        elif isinstance(kind, list) and isinstance(value, list) and all(isinstance(row, dict) for row in value):
            for row in value:
                check_settings(row, kind[0], file, f"[{inner}]")
        elif isinstance(kind, dict | list):
            brackets = f"[{inner}]" if isinstance(kind, dict) else f"[[{inner}]]"
            raise UserError(f"`{key}` in {place} is not a table.", f"Write it as {brackets}, with its settings below.")
        elif not fits(value, kind):
            raise UserError(f"`{key}` in {place} is not {KINDS[kind]}.", "Correct it.")


def fits(value: object, kind: type | str) -> bool:
    if kind in (list, NUMBERS):
        return isinstance(value, list) and all(type(each) is (int if kind == NUMBERS else str) for each in value)
    return type(value) is kind
