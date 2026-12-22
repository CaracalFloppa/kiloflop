"""The files of a game that are made from a library's public source.

Such a file is not in the game's repository when it is not ours to share. The repository has a recipe for it instead,
in the text file that `sources` names in libraries.toml, one such file for each library:

    src/lib/nitro/os/os_irq.c
      from libraries/os/src/os_irq.c
      = 1-57
      + static u32 our_own_line;
      = 60-112
      = 58 indent 2 tabs

The path in the game comes first, then the library's file it is made from, then its lines: `=` takes lines of that file
by number, with another indentation if one is given, and `+` is a line of our own. A `\\` at the end means that the last
line has no line end. A recipe that says no more than `from` stands for an exact copy. In any other file, line ends are
LF, whatever the library's file has.

`kiloflop setup` follows the recipes. `kiloflop library` writes one, after you have changed or added such a file.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from kiloflop.errors import UserError
from kiloflop.files import write_if_changed
from kiloflop.game import LIBRARIES_FILE, Game, Library

ENCODING = "latin-1"                    # gives every byte back as it was, whatever encoding a library uses
NO_LINE_END = "\\"
WORTH_COPYING = 12                      # a line shorter than this is not looked for elsewhere in the library's file
EXCLUDED = ("# Made by `kiloflop setup` from the libraries' own sources:", "# (the end of what `kiloflop setup` made)")


@dataclass
class Recipe:
    path: str                           # in the game
    original: str                       # in the library
    steps: list[str] = field(default_factory=list)

    def make(self, original: bytes) -> bytes:
        """The file, from the contents of the library's."""
        if not self.steps:
            return original
        lines, made = split_lines(original), []
        for step in self.steps:
            if step.startswith("+"):
                made.append(step[2:])
            elif taken := re.fullmatch(r"= (\d+)(?:-(\d+))?(?: indent (\d+) (tabs|spaces))?", step):
                first, last = int(taken[1]), int(taken[2] or taken[1])
                if taken[3]:
                    indentation = ("\t" if taken[4] == "tabs" else " ") * int(taken[3])
                    made.append(indentation + lines[first - 1].lstrip())
                else:
                    made += lines[first - 1:last]
        end = "" if self.steps[-1] == NO_LINE_END else "\n"
        return ("\n".join(made) + end).encode(ENCODING)

    def text(self) -> str:
        return "\n".join([self.path, f"  from {self.original}", *(f"  {step}" for step in self.steps)]) + "\n"


def split_lines(contents: bytes) -> list[str]:
    return contents.decode(ENCODING).replace("\r\n", "\n").removesuffix("\n").split("\n")


def read_recipes(path: Path) -> list[Recipe]:
    recipes: list[Recipe] = []
    for line in path.read_text(encoding=ENCODING).split("\n") if path.is_file() else []:
        if line.startswith("  from "):
            recipes[-1].original = line.removeprefix("  from ")
        elif line.startswith("  "):
            recipes[-1].steps.append(line[2:])
        elif line and not line.startswith("#"):
            recipes.append(Recipe(line, ""))
    return recipes


# ------------------------------------------------------------------------------------------- following the recipes

def write_library_sources(game: Game) -> None:
    """Write each file that is missing or that a changed recipe is about. A file with changes by the user stays."""
    record = game.root / "vendor" / ".sources.json"     # what this wrote last time: path -> SHA-256
    written = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
    count, changed_by_user = 0, []
    for library, recipe in all_recipes(game):
        contents = recipe.make(read_original(game, library, recipe.original))
        path = game.root / recipe.path
        found = path.read_bytes() if path.is_file() else None
        if found not in (None, contents) and sha256(found) != written.get(recipe.path):
            changed_by_user.append(recipe.path)
            continue
        if found != contents:
            write_if_changed(path, contents)
            count += 1
        written[recipe.path] = sha256(contents)
    write_if_changed(record, json.dumps(written, indent=0))
    hide_from_git(game)
    if count:
        print(f"Library files written from their public sources: {count}")
    if changed_by_user:
        print("\n  ".join(["These library files have changes of yours, and stay as they are:", *changed_by_user]))
        print("To keep such a change, record it with `kiloflop library FILE`. To undo it, delete the file and run "
              "`kiloflop setup` again.")


def all_recipes(game: Game) -> list[tuple[Library, Recipe]]:
    return [(library, recipe) for library in game.libraries if library.sources
            for recipe in read_recipes(library.sources)]


def read_original(game: Game, library: Library, name: str) -> bytes:
    path = game.root / "vendor" / library.name / name
    if not path.is_file():
        raise UserError(f"{path.relative_to(game.root)} does not exist, but a file of the game is made from it.",
                        f"Correct the path in the file that `sources` names in {LIBRARIES_FILE}, or run "
                        "`kiloflop setup` if the library is not there.")
    return path.read_bytes()


def hide_from_git(game: Game) -> None:
    """List the files in this clone's own ignore file, so that `git status` doesn't show them as new. Git goes on
    showing changes in the files that a repository does hold."""
    result = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-path", "info/exclude"],
                            cwd=game.root, capture_output=True, text=True)
    if result.returncode:
        return                                          # not a git repository: a downloaded copy
    path = Path(result.stdout.strip())
    first, last = EXCLUDED
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    others = re.sub(rf"^{re.escape(first)}\n.*?^{re.escape(last)}\n", "", text, flags=re.M | re.S)
    lines = [first, *(f"/{recipe.path}" for _, recipe in all_recipes(game)), last]
    write_if_changed(path, "\n".join([others.rstrip(), *lines]) + "\n")


def sha256(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


# ------------------------------------------------------------------------------------------------ writing a recipe

def record_library_file(game: Game, file: Path, original: Path | None = None) -> None:
    """Write the recipe for a file of the game as it is now. `original` is the file in vendor/ it was made from, which
    a file with a recipe doesn't need."""
    path = game.path_inside(file)
    recipes = {recipe.path: (library, recipe) for library, recipe in all_recipes(game)}
    if original:
        name, _, inside = game.path_inside(original).removeprefix("vendor/").partition("/")
        library = next((library for library in game.libraries if library.name == name), None)
    elif path in recipes:
        library, inside = recipes[path][0], recipes[path][1].original
    else:
        raise UserError(f"{path} has no recipe yet.",
                        f"Say which file of a library it was made from: kiloflop library {path} vendor/...")
    if not library or not library.sources:
        raise UserError(f"{LIBRARIES_FILE} gives no `sources` file for the library {path} comes from.",
                        "Kiloflop's docs/config.md describes that setting.")
    contents = (game.root / path).read_bytes()
    recipe = Recipe(path, inside, recipe_steps(read_original(game, library, inside), contents))
    others = [other for other in read_recipes(library.sources) if other.path != path]
    texts = [other.text() for other in sorted([*others, recipe], key=lambda other: other.path)]
    write_if_changed(library.sources, "\n".join(texts).encode(ENCODING))
    hide_from_git(game)
    print(f"{library.sources.relative_to(game.root).as_posix()} has the recipe for {path}")


def recipe_steps(original: bytes, contents: bytes) -> list[str]:
    """The steps that make `contents` out of `original`. Everything that can be a line number is one."""
    if original == contents:
        return []
    lines, wanted = split_lines(original), split_lines(contents)
    places, unindented = defaultdict(list), {}
    for number, line in enumerate(lines):
        places[line].append(number)
        unindented.setdefault(line.lstrip(), number)

    def lines_in_common(start: int, position: int) -> int:
        length = 0
        while lines[start + length:start + length + 1] == wanted[position + length:position + length + 1] != []:
            length += 1
        return length

    steps, position, expected = [], 0, 0                # expected: the original's line that comes next
    while position < len(wanted):
        line = wanted[position]
        start = max(places[line], key=lambda place: (lines_in_common(place, position), place == expected), default=0)
        length = lines_in_common(start, position)
        text = line.lstrip()
        indentation = line.removesuffix(text)
        if length > 1 or length and (start == expected or len(text) >= WORTH_COPYING):
            steps.append(f"= {start + 1}-{start + length}" if length > 1 else f"= {start + 1}")
            position, expected = position + length, start + length
        elif text in unindented and len(text) >= WORTH_COPYING and indentation.strip(indentation[:1]) == "":
            unit = "tabs" if indentation.startswith("\t") else "spaces"
            expected = unindented[text] + 1
            steps.append(f"= {expected} indent {len(indentation)} {unit}")
            position += 1
        else:
            steps.append(f"+ {line}" if line else "+")
            position += 1
    return steps if contents.endswith(b"\n") else [*steps, NO_LINE_END]
