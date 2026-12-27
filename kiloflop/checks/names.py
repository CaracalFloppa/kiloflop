"""Do symbols.txt and the file of names agree, and is no replaced word back?

The project's file of names holds what is known about each function and variable: `names` in the game's config. A name
in symbols.txt has to be the one there, unless it is still one that dsd made up from the address. And a function of the
game's own code that has a name has to be there, with what the name is based on: otherwise somebody made it up.

In a game with several versions an entry is about the first of them. What only another version has gets an entry with
`version: rev1` and the address there. The other names are checked by the first version alone.

The other half is `words` in the config, a file with three tables of words, and one that says where to look. A line of
the first three has what was replaced, and what to write:

    [words]                             # wrong anywhere, in any case and also as part of another word
    colour = "color"

    [names]                             # wrong as a name, exactly like this
    NPC_SMITH = "NPC_BLACKSMITH"

    [parts]                             # wrong as a part of a name, in any case: HenHouse, hen_state. The word alone
    HEN = "CHICKEN"                     # is right, where a comment or a file's name quotes it. So is a name that has
    WITCH = "WITCH_PRINCESS"            # the replacement already

    [look]                              # patterns
    files = ["src/*", "docs/*"]         # where to look
    skip = ["src/lib/*"]                # and where not to
    kept_names = ["FALSE_*"]            # names with such a part that are right, as those of the original's files

A line that has to have such a word says why: `word-ok: the reason`.
"""
from __future__ import annotations

import functools
import re
from fnmatch import fnmatchcase

import yaml

from kiloflop.checks import Report, Skipped
from kiloflop.checks.text import is_excepted
from kiloflop.checks.tree import Tree, path_in
from kiloflop.formats.dsd import AUTOMATIC_NAME, read_delinks, read_symbols
from kiloflop.game import Game, read_toml

MADE_BY_THE_COMPILER = re.compile(r"^_Z.*[CD]\dE|^_ZT|^__sinit_")     # constructors, thunks, what runs at the start


def check(tree: Tree) -> Report:
    settings = tree.game.checks
    if not settings.names and not settings.words:
        raise Skipped("the game has no list of names or of words")
    problems, summary, looked_at = [], [], []
    if settings.names:
        entries = read_entries(tree)
        count, known = 0, set()
        for version, game in zip(("", *tree.game.other_versions), tree.game.versions, strict=True):
            same, found = disagreements(tree, game, entries.get(version, {}))
            problems += found + names_without_an_entry(tree, game, entries.get(version, {}), known)
            count += same
            known |= {symbol.name for module in game.modules for symbol in read_symbols(module.symbols)}
        problems += [f"{settings.names.name} has entries for {version}, and kiloflop.toml no such version"
                     for version in entries if version not in ("", *tree.game.other_versions)]
        looked_at.append(count)
        summary.append(f"{count} names are the same in {settings.names.name}")
    if settings.words:
        count, found = replaced_words(tree)
        problems += found
        looked_at.append(count)
        summary.append(f"no replaced word in {count} files")
    return Report(min(looked_at), ", ".join(summary) if not problems else "", problems)


def read_entries(tree: Tree) -> dict[str, dict[tuple[str, int], str]]:
    return entries_in(tree.read(tree.configured("names")))


def entries_in(text: str) -> dict[str, dict[tuple[str, int], str]]:
    """The file of names: for each version, "" for the first, the name of what is at an address of a module."""
    contents = yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    entries: dict[str, dict[tuple[str, int], str]] = {}
    for entry in [*(contents.get("functions") or ()), *(contents.get("data") or ())]:
        place = entry.get("program", "arm9").replace("arm9", "main"), entry["addr"]
        entries.setdefault(entry.get("version", ""), {})[place] = entry["name"]
    return entries


def disagreements(tree: Tree, game: Game, entries: dict[tuple[str, int], str]) -> tuple[int, list[str]]:
    """How many addresses have a name in symbols.txt and in the file of names, and those where the two differ."""
    in_symbols: dict[tuple[str, int], list[str]] = {}
    for module in game.modules:
        tree.seen.add(path_in(game, module.symbols))
        for symbol in read_symbols(module.symbols):
            in_symbols.setdefault((module.name, symbol.address), []).append(symbol.name)
    count, problems = 0, []
    for (module, address), name in entries.items():
        names = in_symbols.get((module, address), [])
        count += bool(names)
        if names and name not in names and not all(map(AUTOMATIC_NAME.fullmatch, names)):
            problems.append(f"{module} 0x{address:08x}: symbols.txt has {names[0]}, and "
                            f"{game.checks.names.name} has {name}. Correct the wrong one")
    return count, problems


def names_without_an_entry(tree: Tree, game: Game, entries: dict[tuple[str, int], str], known: set[str]) -> list[str]:
    """The functions of the game's own sources that have a name in symbols.txt, but no entry in the file of names, and
    are not `known` from an earlier version. What the compiler makes by itself, such as a constructor, has the name of
    its class."""
    problems = []
    for module in game.modules:
        tree.seen.add(path_in(game, module.delinks))
        ranges = [area for file in read_delinks(module.delinks)[1] if game.is_own_code(file.source)
                  for area in file.ranges]
        for symbol in read_symbols(module.symbols):
            if (symbol.is_function and not symbol.is_label and (module.name, symbol.address) not in entries
                    and symbol.name not in known
                    and not AUTOMATIC_NAME.search(symbol.name) and not MADE_BY_THE_COMPILER.search(symbol.name)
                    and any(area.start <= symbol.address < area.end for area in ranges)):
                problems.append(f"{module.name} 0x{symbol.address:08x}: {game.checks.names.name} has no entry for "
                                f"{symbol.name}. Add one that says how you know the name, or take the name out")
    return problems


def replaced_words(tree: Tree) -> tuple[int, list[str]]:
    """How many files were searched, and each place that has a replaced word."""
    path = tree.configured("words")
    config = read_toml(tree.game.root / path)
    words = {word.lower(): use for word, use in config.get("words", {}).items()}
    anywhere = re.compile("|".join(map(re.escape, words)) or r"(?!)", re.I)
    names = config.get("names", {})
    parts = config.get("parts", {})
    look = {"files": tree.game.checks.own_code, **config.get("look", {})}

    @functools.cache                    # a name stands in many places
    def correction(name: str) -> str | None:
        if name in names:
            return names[name]
        pieces = "_".join(["", *words_of(name), ""])
        for part, use in parts.items():
            if f"_{part}_" in pieces.replace(f"_{use}_", "__") and pieces != f"_{part}_":
                if not any(fnmatchcase(name, kept) for kept in look.get("kept_names", ())):
                    return f"a name with {use}, not {part}"
        return None

    skipped = {path, *tree.files(*look.get("skip", ()))}
    files = [file for file in tree.files(*look["files"]) if file not in skipped]
    problems = []
    for file in files:
        lines = tree.read(file).split("\n")
        for number, line in enumerate(lines, 1):
            found = {word: words[word.lower()] for word in anywhere.findall(line)}
            found |= {name: use for name in re.findall(r"[A-Za-z_]\w*", line) if (use := correction(name))}
            if found and not is_excepted(lines, number, "word-ok"):
                problems += [f'{file}:{number}: "{word}": write {use}' for word, use in found.items()]
    return len(files), problems


def words_of(name: str) -> list[str]:
    """The words of a name, in capitals: HenHouse, hen_house and HEN_HOUSE all have the same. A number is a word."""
    return [word.upper() for word in re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", name)]
