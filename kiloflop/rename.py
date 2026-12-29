"""`kiloflop rename OLD NEW`: give something another name, everywhere at once.

    kiloflop rename func_ov002_02123456 count_eggs
    kiloflop rename Chicken Hen                         a class: every function of it gets a new name in symbols.txt
    kiloflop rename Chicken::lay Chicken::lay_egg       a member that symbols.txt has: a function or a static variable

A name has to be the same in the sources, in symbols.txt and in the project's file of names, or the game no longer
links. The compiler writes C++ names in a form of its own, `_ZN7Chicken3layEv`, where a number says how long the next
name is. That is what symbols.txt has, and `name_parts` finds the names in it.

In the sources, this replaces a word. It does not know what a word stands for, so it says no to `Chicken::lay` when
another class has a `lay` as well. A code editor with clangd can rename that one, and `--symbols-only` does the rest.
A field of a class is in no symbol, so nothing here shows which other classes have one of that name: it says no as well.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from kiloflop.checks.names import entries_in
from kiloflop.checks.text import COMMENT, LITERAL
from kiloflop.checks.tree import Tree, path_in
from kiloflop.errors import UserError
from kiloflop.fix import lay_out
from kiloflop.formats.dsd import DsdSymbol, Module, read_delinks, read_symbols
from kiloflop.game import Game

# Numbers in the compiler's names that are not the length of a name: a reference to an earlier part (S1_) or to a
# template's argument (T0_), an array's size (A4_), a constructor or destructor (C1, D0), an offset (Thn8_), and a value
# in a template's arguments (Li7E).
OTHER_NUMBER = re.compile(r"S[0-9A-Z]*_|T\d*_|A\d+_|[CD]\d|hn?\d+_|L[a-z]n?\d+E")
INCLUDE = r"^[ \t]*#[ \t]*include\b[^\n]*"          # the name of a file, which stays
SHOWN = 10                                          # how many places to list


@dataclass(frozen=True)
class Name:
    """What the user typed: `Chicken::lay` is the word `lay` in the scope `Chicken`."""
    scope: str
    word: str

    @classmethod
    def parse(cls, text: str) -> Name:
        if not re.fullmatch(r"([A-Za-z_]\w*::)*[A-Za-z_]\w*", text):
            raise UserError(f"{text} is not a name.", "Write it as in the source: count_eggs, or Chicken::lay_egg.")
        scope, _, word = text.rpartition("::")
        return cls(scope, word)


@dataclass(frozen=True)
class Change:
    """A symbol that gets another name."""
    module: Module
    symbol: DsdSymbol
    new_name: str


def rename(game: Game, old_text: str, new_text: str, symbols_only: bool = False) -> None:
    old, new = Name.parse(old_text), Name.parse(new_text)
    if new.scope not in ("", old.scope):
        raise UserError(f"{old_text} would move to {new.scope}, and this only gives it another name.",
                        "Change the class in the source first.")
    # One source defines the name in every version of the game.
    version_of = {module: each.version for each in game.versions for module in each.modules}
    symbols = {module: read_symbols(module.symbols) for module in version_of}
    check_scope(old, symbols, symbols_only)
    changes = [Change(module, symbol, new_name) for module, rows in symbols.items() for symbol in rows
               if (new_name := renamed(symbol.name, old, new.word)) != symbol.name]
    check_changes(game, changes, symbols)

    # Everything is worked out before the first file is written.
    texts = {path_in(game, module.symbols): with_new_symbols(module, changes) for module in symbols}
    names = game.checks.names
    if names and names.is_file():
        texts[path_in(game, names)] = with_new_entries(names.read_text(encoding="utf-8"), changes, version_of)
        check_entries(path_in(game, names), texts[path_in(game, names)], changes, version_of)
    uncertain: list[str] = []
    if not symbols_only:
        sources, uncertain = with_new_words(game, old.word, new.word, set(texts))
        texts |= sources
    written = [path for path, text in texts.items() if write(game.root / path, text)]
    if not written:
        raise UserError(f"Nothing here is called {old_text}.")
    if (game.root / ".clang-format").is_file():             # lines have another length now
        lay_out(game, [path for path in Tree(game).own_code() if path in written])

    print(f"{old_text} is {new.word} now, in {len(changes)} symbols and these files:")
    print("\n".join(f"  {path}" for path in written))
    if uncertain:
        print(f'"{old.word}" is still in these comments and documents, where it may be an ordinary word:')
        print("\n".join(f"  {place}" for place in uncertain[:SHOWN]))
        if len(uncertain) > SHOWN:
            print(f"  and {len(uncertain) - SHOWN} more")
    print("Look at `git diff`, then run `ninja`: it fails if the new name gets in the way of another.")


def name_parts(symbol: str) -> list[tuple[int, int, str]]:
    """Where a symbol has names from the source: start, end, and the scope each is in."""
    if not symbol.startswith("_Z"):
        # `file$name` is private to a file, `name@file` one of several copies, `name$12` numbered by the compiler.
        name = re.search(r"(?:(?<=\$)|^)([A-Za-z_]\w*)(?=$|@|\$\d)", symbol)
        return [(name.start(), name.end(), "")] if name else []
    parts, scope = [], []
    position = re.match(r"_Z(T[A-Z])?", symbol).end()       # `_ZTV` starts the name of a class's vtable
    while position < len(symbol) and symbol[position] not in "@$":
        if other := OTHER_NUMBER.match(symbol, position):
            position, scope = other.end(), []
        elif length := re.compile(r"\d+").match(symbol, position):
            start, end = length.end(), length.end() + int(length[0])
            parts.append((start, end, "::".join(scope)))
            position, scope = end, [*scope, symbol[start:end]]
        else:
            position, scope = position + 1, []
    return parts


def renamed(symbol: str, old: Name, new_word: str) -> str:
    """The symbol with its new name, and with the new length before it if it is one of the compiler's."""
    for start, end, scope in reversed(name_parts(symbol)):
        if symbol[start:end] == old.word and old.scope in ("", scope):
            if symbol.startswith("_Z"):
                before = symbol[:start - len(str(end - start))]
                symbol = f"{before}{len(new_word)}{new_word}{symbol[end:]}"
            else:
                symbol = symbol[:start] + new_word + symbol[end:]
    return symbol


def check_scope(old: Name, symbols: dict[Module, list[DsdSymbol]], symbols_only: bool) -> None:
    if not old.scope or symbols_only:
        return
    scopes = {scope for rows in symbols.values() for symbol in rows for start, end, scope in name_parts(symbol.name)
              if symbol.name[start:end] == old.word}
    if not scopes:
        raise UserError(
            f"No symbol is called {old.scope}::{old.word}. If it is a field, Kiloflop can't tell it from another "
            f"class's {old.word} in the sources.",
            "Rename it in a code editor with clangd. A field is in no symbol, so there is nothing else to do.\n"
            f"If every {old.word} in the project should change, leave out the class: kiloflop rename {old.word} NEW")
    if others := sorted(scopes - {old.scope}):
        having = ", ".join(scope or "code outside a class" for scope in others[:SHOWN])
        raise UserError(
            f"{old.word} is also a name in {having}{' and others' if len(others) > SHOWN else ''}, and Kiloflop can't "
            "tell in the sources which one is meant.",
            f"To rename all of them, leave out the class: kiloflop rename {old.word} NEW\n"
            "To rename one, do it in a code editor with clangd. Then run this command again with --symbols-only, once "
            "for each class whose function the editor renamed: those that override it need the new name, too.")


def check_changes(game: Game, changes: list[Change], symbols: dict[Module, list[DsdSymbol]]) -> None:
    """Refuse what can't work: a library's own name, or a name that is taken."""
    files = {module: read_delinks(module.delinks)[1] for module in symbols}
    going = {change.symbol.name for change in changes}
    taken = {symbol.name: symbol for rows in symbols.values() for symbol in rows if symbol.name not in going}
    for change in changes:
        source = next((file.source for file in files[change.module] for area in file.ranges
                       if area.start <= change.symbol.address < area.end), None)
        if source and not game.is_own_code(source):
            raise UserError(f"{change.symbol.name} is in {source}, which is not the project's own code.",
                            "A library's names are those of its public source.")
        if other := taken.get(change.new_name):
            raise UserError(f"There is a {change.new_name} already, at 0x{other.address:08x}.", "Take another name.")


def with_new_symbols(module: Module, changes: list[Change]) -> str:
    new_names = {change.symbol.name: change.new_name for change in changes if change.module == module}
    return re.sub(r"^\S+", lambda name: new_names.get(name[0], name[0]), module.symbols.read_text(encoding="utf-8"),
                  flags=re.M)


def with_new_entries(text: str, changes: list[Change], version_of: dict[Module, str]) -> str:
    """The project's file of names, with the old name kept in `aka`. It is written by hand, so all else stays as it is:
    the comments, the order, the spaces."""
    new_names = {(version_of[change.module], change.module.name, change.symbol.address, change.symbol.name):
                 change.new_name for change in changes}

    def new_entry(entry: re.Match) -> str:
        program = re.search(r"^    program: (\S+)", entry[0], re.M)
        module = program[1].replace("arm9", "main") if program else "main"
        version = re.search(r"^    version: (\S+)", entry[0], re.M)
        name = re.search(r"^    name: (\S+)$", entry[0], re.M)
        new_name = name and new_names.get((version[1] if version else "", module, int(entry[1], 16), name[1]))
        if not new_name:
            return entry[0]
        old_name, rest = name[1], entry[0][name.end():]
        if one := re.search(r"^    aka: ([^\[\s]\S*)$", rest, re.M):
            aka, rest = [one[1]], rest.replace(one[0] + "\n", "", 1)
        elif some := re.search(r"^    aka: \[(.*)\]$", rest, re.M):
            aka, rest = some[1].split(", "), rest.replace(some[0] + "\n", "", 1)
        elif lines := re.search(r"^    aka:\n((?:    - .*\n)+)", rest, re.M):
            aka, rest = re.findall(r"- (.*)", lines[1]), rest.replace(lines[0], "", 1)
        else:
            aka = []
        aka = [other for other in dict.fromkeys([*aka, old_name]) if other != new_name]
        return f"{entry[0][:name.start()]}    name: {new_name}\n    aka: [{', '.join(aka)}]{rest}"

    return re.sub(r"^  - addr: (0x[0-9A-Fa-f]+)\n(?:    .*\n)+", new_entry, text, flags=re.M)


def check_entries(path: str, text: str, changes: list[Change], version_of: dict[Module, str]) -> None:
    """Stop if the file of names has an old name in a layout that with_new_entries doesn't know."""
    left = [change for change in changes
            if re.search(rf"\bname[\"']?\s*:\s*[\"']?{re.escape(change.symbol.name)}(?![\w$@])", text)]
    entries = entries_in(text) if left else {}              # reading it takes a second
    for change in left:
        entries_of_version = entries.get(version_of[change.module], {})
        if entries_of_version.get((change.module.name, change.symbol.address)) == change.symbol.name:
            raise UserError(f"{path} has {change.symbol.name}, but not in the layout that this can change.",
                            f"Nothing was renamed. Write its entry like this, and what else it has below, with four "
                            f"spaces before it:\n  - addr: 0x{change.symbol.address:08x}\n"
                            f"    name: {change.symbol.name}")


def with_new_words(game: Game, old: str, new: str, done: set[str]) -> tuple[dict[str, str], list[str]]:
    """The sources, documents and other text files that have the word, with the new one. Text in quotes stays: it is
    part of the game. In prose, "lay" may be no name at all, so such places are only listed, as the second result."""
    tree = Tree(game)
    own_code = set(tree.own_code())
    config = tuple(f"{path_in(game, each.dsd_config.parent)}/" for each in game.versions)
    done = done | ({path_in(game, game.checks.words)} if game.checks.words else set())
    is_surely_a_name = re.search(r"[_\d]|[a-z][A-Z]", old) is not None
    word = re.compile(rf"\b{old}\b")
    texts, uncertain = {}, []

    def in_code(found: re.Match) -> str:
        if found[0] == old:
            return new
        return word.sub(new, found[0]) if found[0].startswith("/") and is_surely_a_name else found[0]

    for path in tree.files("*"):
        if path in done or path.startswith(config):
            continue
        try:
            text = (game.root / path).read_text(encoding="utf-8")
        except UnicodeDecodeError:                  # not a text file
            continue
        if not word.search(text):
            continue
        if path in own_code:
            texts[path] = re.sub(f"{INCLUDE}|{LITERAL}|{COMMENT}|{word.pattern}", in_code, text, flags=re.S | re.M)
        elif is_surely_a_name:
            texts[path] = word.sub(new, text)
        if not is_surely_a_name and (path in own_code or path.endswith(".md")):
            uncertain += [f"{path}:{number}" for number, line in enumerate(texts.get(path, text).split("\n"), 1)
                          if word.search(line)]
    return texts, uncertain


def write(path: Path, text: str) -> bool:
    """Write a file if its text is new, with the line ends it had."""
    with path.open(encoding="utf-8", newline="") as file:
        before = file.read()
    if before.replace("\r\n", "\n") == text:
        return False
    path.write_text(text, encoding="utf-8", newline="\r\n" if "\r\n" in before else "\n")
    return True
