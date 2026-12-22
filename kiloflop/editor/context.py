"""Write a source's headers as one text: the context of a scratch on decomp.me, which has no game's headers.

The text needs the headers' macros, which preprocessing would take out. So every `#include` is replaced by the header
itself, if the compiler reads it there. That can depend on an `#if`, and on the folders to search. The compiler knows:
asked to preprocess the source, it notes each header it enters.
"""
from __future__ import annotations

import argparse
import re
import shlex
from collections import deque
from itertools import pairwise
from pathlib import Path

from kiloflop.build.compile import local_path
from kiloflop.checks.text import COMMENT, LITERAL
from kiloflop.errors import run
from kiloflop.tools import run_metrowerks

ENCODING = "latin-1"                    # gives every byte back as it was
INCLUDE = re.compile(r"^[ \t]*#[ \t]*include\b[ \t]*(.*?)[ \t]*$", re.M)
ENTERED = re.compile(r'^#line \d+ "(.*)"\s*/\* stack depth (\d+) \*/', re.M)
GUARDED = re.compile(r"\s*(#\s*pragma\s+once|#\s*ifndef\s+(\w+)\s+#\s*define\s+\2\b)")


def headers_entered(preprocessed: str) -> deque[Path]:
    """The headers in the order the compiler enters them. Its notes also say where it returns to a file."""
    entered, depth_before = deque(), 0
    for name, depth in ENTERED.findall(preprocessed):
        if int(depth) > depth_before and not name.startswith("("):      # (command-line defines) is no file
            entered.append(Path(local_path(name.replace("\\\\", "\\"))))
        depth_before = int(depth)
    return entered


def without_comments(text: str) -> str:
    return re.sub(f"({LITERAL})|{COMMENT}", lambda found: found[1] or " ", text, flags=re.S)


def with_headers(text: str, entered: deque[Path], seen: set[Path]) -> str:
    """The text with each header in the place of its `#include`. A header that has a guard is there once."""
    def header(include: re.Match) -> str:
        if not entered or Path(include[1].strip('<>"')).name.lower() != entered[0].name.lower():
            return ""                   # behind an `#if` that is false
        path = entered.popleft()
        contents = without_comments(path.read_text(ENCODING))
        if path in seen and GUARDED.match(contents):
            return ""
        seen.add(path)
        return with_headers(contents, entered, seen)

    return INCLUDE.sub(header, text)


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("compiler", type=Path, help="the folder of the compiler's version")
    arguments.add_argument("source", type=Path)
    arguments.add_argument("target", type=Path)
    arguments.add_argument("--flags", type=Path, help="a file with the compiler's own flags")
    options = arguments.parse_args()
    flags = shlex.split(options.flags.read_text(encoding="utf-8"))
    run_metrowerks(options.compiler / "mwccarm.exe", [*flags, "-E", options.source.as_posix(),
                                                      "-o", options.target.as_posix()])
    entered = headers_entered(options.target.read_text(ENCODING))
    includes = [line[0] for line in INCLUDE.finditer(without_comments(options.source.read_text(ENCODING)))]
    includes = [f'#include "{name}"' for flag, name in pairwise(flags) if flag == "-include"] + includes
    context = with_headers("\n".join(includes), entered, set())
    # An empty line after a backslash is the end of a macro.
    options.target.write_text(re.sub(r"(?<!\\)\n\s*\n", "\n", context), ENCODING, newline="\n")


if __name__ == "__main__":
    run(main)
