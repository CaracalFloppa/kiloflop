"""Headers in which a mod finds the game's own version of each function it replaces.

A mod that replaces `Chicken::lay` can call `lay_native`. C++ needs a declaration of that, inside the class. So the
header with the class is copied for the mod, with one more line behind the one that declares `lay`:

    class Chicken {
        virtual int lay(int count);
        int lay_native(int count);

The new line is not `virtual` and declares no variable, so the class has the same layout as in the game. The copies come
first among the include folders.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

from kiloflop.errors import UserError
from kiloflop.files import write_if_changed
from kiloflop.mods.names import NATIVE, FunctionName, read_name

ENCODING = "latin-1"                    # gives every byte back as it was
COMMENT_OR_TEXT = re.compile(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)
DIRECTIVE = re.compile(r"^[ \t]*#.*?(?<!\\)$", re.M | re.S)
ACCESS = re.compile(r"\s*(?:public|protected|private)\s*:(?!:)")


class Header:
    """A header, and the lines that its copy gets."""

    def __init__(self, path: Path, name: str):
        self.name = name                # as sources include it
        self.text = path.read_text(encoding=ENCODING)
        self.code = blank(DIRECTIVE, blank(COMMENT_OR_TEXT, self.text))     # the same length, for looking at the code
        self.new_lines: list[tuple[int, str]] = []

    def class_body(self, class_name: str) -> tuple[int, int] | None:
        """From its opening brace to its closing one."""
        head = re.search(rf"^[ \t]*(?:class|struct)[ \t]+{class_name}\b[^;{{()]*\{{", self.code, re.M)
        return head and (head.end() - 1, closing(self.code, head.end() - 1))

    def members(self, function: str, body: tuple[int, int]) -> Iterator[re.Match]:
        """Where a class's own function of this name is declared, and not one of a class inside it."""
        depth, spelled = 0, r"\s*".join(re.escape(word) for word in re.findall(r"\w+|\[\]", function))
        for found in re.compile(rf"[{{}}]|\b{spelled}(?=\s*\()").finditer(self.code, body[0] + 1, body[1]):
            if found[0] in "{}":
                depth += 1 if found[0] == "{" else -1
            elif not depth:
                yield found

    def prototypes(self, function: str) -> Iterator[re.Match]:
        """Where a function outside any class is declared."""
        for found in re.finditer(rf"(?<![\w.>:]){function}(?=\s*\()", self.code):
            before = self.code[self.statement_start(found.start()):found.start()]
            end = closing(self.code, self.code.index("(", found.end()))
            is_call = re.search(r"[=()]|\breturn\b", before)
            if before.strip() and not is_call and re.match(r"\s*;", self.code[end + 1:]):
                yield found

    def statement_start(self, position: int) -> int:
        start = max(self.code.rfind(end, 0, position) for end in ";{}") + 1
        label = ACCESS.match(self.code, start, position)
        return label.end() if label else start

    def declare_native(self, function: FunctionName, found: re.Match) -> None:
        """Declare the game's version of a function behind the statement that declares the function."""
        parameters_end = closing(self.code, self.code.index("(", found.end()))
        end = re.compile(r"[;{]").search(self.code, parameters_end).start()
        before = self.code[self.statement_start(found.start()):found.start()]
        after = re.sub(r"\s*=\s*0\s*$|\s*\boverride\b", "", self.code[found.end():end].rstrip())
        before = re.sub(r"\bvirtual\s+", "", before)
        if function.function != function.identifier and "static" not in before:
            before = f"static {before}"             # `operator new` is static without saying so
        statement_end = closing(self.code, end) if self.code[end] == "{" else end
        line = " ".join(f"{before}{function.identifier}{NATIVE}{after}".split())
        self.new_lines.append((self.line_end(statement_end), f"    {line};    // the game's own\n"))

    def line_end(self, position: int) -> int:
        """The end of the line, or of the last line of a comment that starts on it."""
        end = self.text.index("\n", position)
        for comment in COMMENT_OR_TEXT.finditer(self.text):
            if comment.start() < end < comment.end():
                return self.line_end(comment.end())
        return end + 1

    def write(self, folder: Path) -> None:
        text = self.text
        for position, line in sorted(set(self.new_lines), reverse=True):
            text = text[:position] + line + text[position:]
        write_if_changed(folder / self.name, text.encode(ENCODING))


def blank(pattern: re.Pattern, text: str) -> str:
    """The text with spaces in place of what matches."""
    return pattern.sub(lambda found: re.sub(r"[^\n]", " ", found[0]), text)


def closing(code: str, position: int) -> int:
    """The bracket that closes the one at this position."""
    opens, closes, depth = code[position], {"{": "}", "(": ")"}[code[position]], 0
    for index in range(position, len(code)):
        depth += (code[index] == opens) - (code[index] == closes)
        if not depth:
            return index
    raise ValueError(f"nothing closes the {opens} at {position}")


def write_native_headers(names: list[str], include_folders: list[Path], folder: Path) -> None:
    """Write the copies into `folder`. `include_folders` are the game's, in the order the compiler searches them."""
    members: dict[str, list[FunctionName]] = defaultdict(list)
    functions = []
    for function in sorted({read_name(name) for name in names}, key=lambda each: (each.owner, each.function)):
        if function.owner:
            members[function.owner].append(function)
        else:
            functions.append(function)
    words = re.compile(rf"\b(?:{'|'.join([*members, *(each.function for each in functions)])})\b")
    headers = [Header(path, name) for name, path in find_headers(include_folders).items()
               if names and words.search(path.read_text(encoding=ENCODING))]

    for owner, its_functions in members.items():
        with_class = [(header, body) for header in headers if (body := header.class_body(owner))]
        if len(with_class) != 1:
            raise UserError(f"MOD_REPLACES of a member of {owner}: {len(with_class)} headers of the game define this "
                            "class.", "A mod can only replace members of a class that exactly one header defines.")
        header, body = with_class[0]
        for function in its_functions:
            found = list(header.members(function.function, body))
            if len(found) != 1:
                raise UserError(f"MOD_REPLACES of {owner}::{function.function}: {header.name} declares {len(found)} "
                                "functions of this name.", "A mod can only replace a member whose class has "
                                "exactly one of its name." if found else "It may have another name now.")
            header.declare_native(function, found[0])
    for function in functions:
        for header in headers:
            for found in header.prototypes(function.function):
                header.declare_native(function, found)
    for header in headers:
        if header.new_lines:
            header.write(folder)


def find_headers(folders: list[Path]) -> dict[str, Path]:
    """Every header, by the name that sources include it by. The first folder that has it wins."""
    found: dict[str, Path] = {}
    for folder in folders:
        for path in sorted(folder.rglob("*.h*")):
            if path.suffix in (".h", ".hpp"):
                found.setdefault(path.relative_to(folder).as_posix(), path)
    return found
