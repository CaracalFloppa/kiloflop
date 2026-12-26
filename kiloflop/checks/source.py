"""Is the game's own code C++ as its developers could have written it?

A match can be forced: with assembly, with statements that do nothing, or with an address where a name belongs. The
bytes are right and the source is worth little, and a changed game breaks on the addresses. RULES lists what gives such
code away. A line that needs one of these says why: `// source-ok: the reason`.
"""
from __future__ import annotations

import re

from kiloflop.checks import Report
from kiloflop.checks.text import is_excepted, line_of, without_comments
from kiloflop.checks.tree import Tree
from kiloflop.formats.dsd import read_delinks

BYTE_POINTER = r"\(\s*(?:const\s+)?(?:(?:un)?signed\s+char|char|[us]8)\s*(?:const\s*)?\*\s*\)"
NUMBER = r"(?:0x[0-9A-Fa-f]+|\d+)\b"
PLACE = r"[A-Za-z_]\w*(?:(?:\.|->)\w+|\[\w+\])*"

RULES = [(re.compile(pattern, re.M), problem) for pattern, problem in (
    (r"\b(?:asm|__asm|__asm__)\b",
     "assembly. Write it in C++"),
    (rf"{BYTE_POINTER}\s*{PLACE}(?:\([^()]*\))?\s*\+\s*{NUMBER}|\({BYTE_POINTER}\s*{PLACE}\s*\)\s*\[\s*{NUMBER}\s*\]",
     "a field read by its offset. Give the struct or class a member there"),
    (r"\(\s*(?:const\s+|volatile\s+)*[A-Za-z_][\w\s]*\*+\s*\)\s*\(\s*[\w.>-]+\s*\+\s*0x[0-9A-Fa-f]+\s*\)",
     "a field read by its offset. Give the struct or class a member there"),
    (r"\(\s*\*?\s*\(\s*[A-Za-z_][\w\s*]*\(\s*\*\s*\)\s*\([^()]*\)\s*\)\s*&?\s*[A-Za-z_]\w*\s*\)\s*\(",
     "a call through a cast. Correct the function's declaration instead"),
    (rf"^\s*({PLACE})\s*=\s*\1\s*;|\b({PLACE})\s*\*\s*2\s*-\s*\2\b|\*\s*1\b(?![.\w])|\(\s*void\s*\)\s*this\s*;",
     "a statement or calculation that does nothing. The original's source had no reason for it"),
)]
FAKE_MATCH = re.compile(r"\b(?:FAKEMATCH|PROTO_CAST)\b")

# Where the linker puts things: main memory after its first byte, and the fast instruction memory. The rest of the DS's
# memory has fixed addresses, which a source may use.
ADDRESS = re.compile(r"\b0x0([0-9A-Fa-f]{7})\b", re.I)
PLACED_BY_THE_LINKER = ((0x01FF8000, 0x02000000), (0x02000001, 0x023E0000))


def check(tree: Tree) -> Report:
    files, problems = tree.own_code(), []
    for path in files:
        text = tree.read(path)
        lines, code = text.split("\n"), without_comments(text)
        found = [(match, problem) for rule, problem in RULES for match in rule.finditer(code)]
        found += [(match, f"the address {match[0]}. Use the name of what is there")
                  for match in ADDRESS.finditer(code)
                  if any(start <= int(match[1], 16) < end for start, end in PLACED_BY_THE_LINKER)]
        found += [(match, f"marked {match[0]}: it only matches by a trick")
                  for match in FAKE_MATCH.finditer(text)]
        numbered = {(line_of(text, match.end() - len(match[0].lstrip())), problem) for match, problem in found}
        problems += [f"{path}:{number}: {problem}" for number, problem in sorted(numbered)
                     if not is_excepted(lines, number, "source-ok")]
    for path in tree.own_assembly():
        files.append(path)
        if not is_excepted(tree.read(path).split("\n"), 1, "source-ok"):
            problems.append(f"{path}:1: assembly. Write it in C++")
    problems += unused_sources(tree, files)
    return Report(len(files), f"{len(files)} sources and headers", problems)


def unused_sources(tree: Tree, files: list[str]) -> list[str]:
    modules = [module for game in tree.game.versions for module in game.modules]        # a source can be in one only
    built = {entry.source for module in modules for entry in read_delinks(module.delinks)[1]}
    tree.seen |= {module.delinks.relative_to(tree.game.root).as_posix() for module in modules}
    return [f"{path}: no delinks.txt has an entry for this source, so it is not in the game" for path in files
            if path.endswith((".c", ".cpp", ".s")) and path not in built]
