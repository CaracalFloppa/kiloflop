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

A file can have lines of a second library, when that one has what the first is lacking. `with` names its file after
`from`, by its place in `vendor/`, and `&` takes its lines as `=` takes the first one's:

    src/lib/wifi/dwc_friend.c
      from libraries/base/src/dwc_friend.c
      with another-library/src/dwc/dwc_friend.c
      = 1-20
      & 31-44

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
    second: str | None = None           # in vendor/

    def make(self, original: bytes, second: bytes = b"") -> bytes:
        """The file, from the contents of the library's, and of the second library's if it has one."""
        if not self.steps:
            return original
        sources, made = {"=": split_lines(original), "&": split_lines(second)}, []
        steps = self.steps[:-1] if self.steps[-1] == NO_LINE_END else self.steps
        for step in steps:
            if step == "+" or step.startswith("+ "):
                made.append(step[2:])
            elif taken := re.fullmatch(r"([=&]) (\d+)(?:-(\d+)| indent (\d+) (tabs|spaces))?", step):
                lines, first, last = sources[taken[1]], int(taken[2]), int(taken[3] or taken[2])
                if not 0 < first <= last <= len(lines):
                    raise UserError(f"The recipe for {self.path} has `{step}`, but that file has {len(lines)} lines.",
                                    "Correct the recipe.")
                if taken[4]:
                    indentation = ("\t" if taken[5] == "tabs" else " ") * int(taken[4])
                    made.append(indentation + lines[first - 1].lstrip())
                else:
                    made += lines[first - 1:last]
            else:
                raise UserError(f"The recipe for {self.path} has `{step}`, which is not a step of a recipe.",
                                "Correct it. Kiloflop's setup/sources.py describes the steps.")
        end = "" if self.steps[-1] == NO_LINE_END else "\n"
        return ("\n".join(made) + end).encode(ENCODING)

    def text(self) -> str:
        sources = [f"from {self.original}", *([f"with {self.second}"] if self.second else [])]
        return "\n".join([self.path, *(f"  {line}" for line in [*sources, *self.steps])]) + "\n"


def split_lines(contents: bytes) -> list[str]:
    return contents.decode(ENCODING).replace("\r\n", "\n").removesuffix("\n").split("\n")


def read_recipes(path: Path) -> list[Recipe]:
    recipes: list[Recipe] = []
    for line in path.read_text(encoding=ENCODING).split("\n") if path.is_file() else []:
        if line.startswith("  ") and not recipes:
            raise UserError(f"{path} starts with `{line.strip()}`.", "The path of the game's file comes first.")
        if line.startswith("  from "):
            recipes[-1].original = line.removeprefix("  from ")
        elif line.startswith("  with "):
            recipes[-1].second = line.removeprefix("  with ")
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
        contents = made_from(game, library, recipe)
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


def made_from(game: Game, library: Library, recipe: Recipe) -> bytes:
    """The file that a recipe makes."""
    second = read_original(game, recipe.second) if recipe.second else b""
    return recipe.make(read_original(game, f"{library.name}/{recipe.original}"), second)


def read_original(game: Game, name: str) -> bytes:
    """A library's file, by its place in `vendor/`."""
    path = game.root / "vendor" / name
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

def record_library_file(game: Game, file: Path, original: Path | None = None, second: Path | None = None) -> None:
    """Write the recipe for a file of the game as it is now. `original` is the file in vendor/ it was made from, which
    a file with a recipe doesn't need. `second` is another one that it has lines of."""
    path = game.path_inside(file)
    if not (game.root / path).is_file():
        raise UserError(f"{path} does not exist, so there is nothing to record.", "Correct the path. If the file has a "
                        "recipe already, `kiloflop setup` makes it.")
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
    if second:
        other = game.path_inside(second).removeprefix("vendor/")
    else:
        other = recipes[path][1].second if path in recipes else None
    library_file, contents = read_original(game, f"{library.name}/{inside}"), (game.root / path).read_bytes()
    if contents != library_file and b"\r\n" in contents:
        contents = contents.replace(b"\r\n", b"\n")     # what the recipe is going to make
        (game.root / path).write_bytes(contents)
        print(f"{path} has LF line ends now, as every file that a recipe makes")
    steps = recipe_steps(library_file, contents, read_original(game, other) if other else b"")
    recipe = Recipe(path, inside, steps, other)
    text = library.sources.read_text(encoding=ENCODING) if library.sources.is_file() else ""
    write_if_changed(library.sources, with_recipe(text, recipe).encode(ENCODING))
    hide_from_git(game)
    print(f"{library.sources.relative_to(game.root).as_posix()} has the recipe for {path}")


def with_recipe(text: str, recipe: Recipe) -> str:
    """The file of recipes with this one in it: in place of its last version, or where its path comes in the order of
    the alphabet. All else stays as it is, comments included."""
    for old in re.finditer(r"^((?:#.*\n)*)([^\s#].*)\n(?:  .*(?:\n|\Z))*", text, re.M):
        if old[2] == recipe.path:
            return text[:old.end(1)] + recipe.text() + text[old.end():]
        if old[2] > recipe.path:
            return f"{text[:old.start()]}{recipe.text()}\n{text[old.start():]}"
    return f"{text.rstrip()}\n\n{recipe.text()}".lstrip()


def recipe_steps(original: bytes, contents: bytes, second: bytes = b"") -> list[str]:
    """The steps that make `contents` out of `original`. Everything that can be a line number is one. Lines that
    `original` doesn't have come from `second`, if that has them."""
    if original == contents:
        return []
    first, other = Lines("=", original), Lines("&", second)
    wanted, steps, position = split_lines(contents), [], 0
    while position < len(wanted):
        taken = first.take(wanted, position) or (other.take(wanted, position) if second else None)
        step, count = taken or (f"+ {wanted[position]}" if wanted[position] else "+", 1)
        steps.append(step)
        position += count
    return steps if contents.endswith(b"\n") else [*steps, NO_LINE_END]


class Lines:
    """The lines of a library's file, to look for the lines of the game's in."""

    def __init__(self, mark: str, contents: bytes):
        self.mark, self.lines = mark, split_lines(contents)
        self.places, self.unindented = defaultdict(list), {}
        self.expected = 0                               # the line that comes next, after the last one that was taken
        for number, line in enumerate(self.lines):
            self.places[line].append(number)
            self.unindented.setdefault(line.lstrip(), number)

    def take(self, wanted: list[str], position: int) -> tuple[str, int] | None:
        """The step that takes `wanted` from `position` on, as many lines as it can, and how many those are."""
        line = wanted[position]
        start = max(self.places.get(line, []), default=0,
                    key=lambda place: (self.in_common(place, wanted, position), place == self.expected))
        length = self.in_common(start, wanted, position)
        text = line.lstrip()
        indentation = line.removesuffix(text)
        if length > 1 or length and (start == self.expected or len(text) >= WORTH_COPYING):
            self.expected = start + length
            return f"{self.mark} {start + 1}-{start + length}" if length > 1 else f"{self.mark} {start + 1}", length
        if text in self.unindented and len(text) >= WORTH_COPYING and indentation.strip(indentation[:1]) == "":
            unit = "tabs" if indentation.startswith("\t") else "spaces"
            self.expected = self.unindented[text] + 1
            return f"{self.mark} {self.expected} indent {len(indentation)} {unit}", 1
        return None

    def in_common(self, start: int, wanted: list[str], position: int) -> int:
        length = 0
        while self.lines[start + length:start + length + 1] == wanted[position + length:position + length + 1] != []:
            length += 1
        return length
