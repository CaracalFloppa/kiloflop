"""Do symbols.txt and the file of names agree, and is no replaced word back?

The project's file of names holds what is known about each function and variable: `names` in the game's config. A name
in symbols.txt has to be the one there, unless it is still one that dsd made up from the address.

The other half is `words` in the config, a file with three tables of words, and one that says
where to look. A line of the first three has what was replaced, and what to write:

    [words]                             # wrong anywhere, in any case and also as part of another word
    colour = "color"

    [names]                             # wrong as a name, exactly like this
    NPC_LILY = "NPC_LANNA"

    [parts]                             # wrong as a part of a name, in any case: LilyHouse, lily_state. The word alone
    LILY = "LANNA"                      # is right, where a comment or a file's name quotes it. So is a name that has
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

from kiloflop.build.place import AUTOMATIC_NAME
from kiloflop.checks import Report, Skipped
from kiloflop.checks.text import is_excepted
from kiloflop.checks.tree import Tree, path_in
from kiloflop.errors import UserError
from kiloflop.formats.dsd import read_symbols
from kiloflop.game import read_toml


def check(tree: Tree) -> Report:
    settings = tree.game.checks
    if not settings.names and not settings.words:
        raise Skipped("the game has no list of names or of words")
    problems, summary, looked_at = [], [], []
    if settings.names:
        count, found = disagreements(tree)
        problems += found
        looked_at.append(count)
        summary.append(f"{count} names are the same in {settings.names.name}")
    if settings.words:
        count, found = replaced_words(tree)
        problems += found
        looked_at.append(count)
        summary.append(f"no replaced word in {count} files")
    return Report(min(looked_at), ", ".join(summary) if not problems else "", problems)


def disagreements(tree: Tree) -> tuple[int, list[str]]:
    """How many addresses have a name in symbols.txt and in the file of names, and those where the two differ."""
    path = tree.game.checks.names
    if not path.is_file():
        raise UserError(f"{path} does not exist.", "`names` under [checks] in kiloflop.toml says where it is.")
    in_symbols: dict[tuple[str, int], list[str]] = {}
    for module in tree.game.modules:
        tree.seen.add(path_in(tree.game, module.symbols))
        for symbol in read_symbols(module.symbols):
            in_symbols.setdefault((module.name, symbol.address), []).append(symbol.name)
    entries = yaml.load(tree.read(path_in(tree.game, path)), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    count, problems = 0, []
    for entry in [*(entries.get("functions") or ()), *(entries.get("data") or ())]:
        module = entry.get("program", "arm9").replace("arm9", "main")
        names = in_symbols.get((module, entry["addr"]), [])
        count += bool(names)
        if names and entry["name"] not in names and not all(map(AUTOMATIC_NAME.fullmatch, names)):
            problems.append(f"{module} 0x{entry['addr']:08x}: symbols.txt has {names[0]}, and {path.name} has "
                            f"{entry['name']}. Correct the wrong one")
    return count, problems


def replaced_words(tree: Tree) -> tuple[int, list[str]]:
    """How many files were searched, and each place that has a replaced word."""
    path = tree.game.checks.words
    tree.seen.add(path_in(tree.game, path))
    config = read_toml(path)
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

    skipped = {path_in(tree.game, path), *tree.files(*look.get("skip", ()))}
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
    """The words of a name, in capitals: LilyHouse, lily_house and LILY_HOUSE all have the same. A number is a word."""
    return [word.upper() for word in re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", name)]
