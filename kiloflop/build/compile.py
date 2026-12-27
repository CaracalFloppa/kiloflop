"""Step 2 of the build: compile or assemble one source file, and record which headers it read.

The compiler is the original one, Metrowerks CodeWarrior, a Windows program. wibo runs it elsewhere. It writes the
headers as Windows paths, so this step rewrites that list for ninja, which compiles the file again when one changes.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
from pathlib import Path

from kiloflop.errors import UserError, run
from kiloflop.tools import run_metrowerks

INCBIN = r"^[ \t]*((?:[\w.$@]+:)?)[ \t]*\.incbin\b"      # a label can be in front, on the same line
LIST_HEADERS = ["-MD", "-gccdep"]       # the compiler and the assembler write them to a .d file beside the object


def compile_source(compiler: Path, source: Path, target: Path, flags: list[str], data_folder: Path) -> None:
    """Make the object `target`. `compiler` is the folder of the compiler's version, and a .s file names the binaries it
    includes from `data_folder` on."""
    if source.suffix == ".s":
        assemble(compiler, source, target, flags, data_folder)
    else:
        compile_c(compiler, source, target, flags)


def compile_c(compiler: Path, source: Path, target: Path, flags: list[str]) -> None:
    warnings = run_metrowerks(compiler / "mwccarm.exe", [*flags, *LIST_HEADERS, "-c", source.as_posix(), "-o",
                                                         target.as_posix()])
    if warnings:
        print(warnings)
    write_header_list(target.with_suffix(".d"), target, headers_read(target))


def assemble(compiler: Path, source: Path, target: Path, flags: list[str], data_folder: Path) -> None:
    """Assemble a .s file. The assembler reads an included binary as text and damages it, so its bytes are written
    into a copy of the source first. It has to say which bytes: `.incbin "file", start, size`."""
    included = []

    def bytes_of(line: re.Match) -> str:
        path, start, size = data_folder / line[2], int(line[3], 0), int(line[4], 0)
        included.append(path.as_posix())
        contents = path.read_bytes()[start:start + size]
        if len(contents) < size:
            raise UserError(f"{source}: {line[0].strip()} goes past the end of the file.",
                            "Correct the start or the size.")
        rows = [contents[index:index + 16] for index in range(0, len(contents), 16)]
        return line[1] + "\n".join("\t.byte " + ", ".join(f"0x{byte:02x}" for byte in row) for row in rows)

    text = re.sub(INCBIN + r'\s+"([^"]+)",\s*(\w+),\s*(\w+)', bytes_of, source.read_text(encoding="utf-8"),
                  flags=re.M)
    if other := re.search(INCBIN + ".*", text, re.M):
        raise UserError(f"{source}: this line does not say which bytes to take: {other[0].strip()}",
                        'Write `.incbin "file", start, size`.')
    copy = target.with_suffix(".s")
    copy.write_text(text, encoding="utf-8", newline="\n")
    run_metrowerks(compiler / "mwasmarm.exe", [*flags, *LIST_HEADERS, copy.as_posix(), "-o", target.as_posix()])
    write_header_list(target.with_suffix(".d"), target, [*included, *headers_read(target)])


def headers_read(target: Path) -> list[str]:
    text = target.with_suffix(".d").read_text(encoding="latin-1")
    return [local_path(header) for header in re.findall(r"^\t(.*?) \\?$", text, re.M)]


def local_path(path: str) -> str:
    """A path the compiler wrote, as this system spells it. wibo shows the whole file system as the drive Z:."""
    if os.name != "nt":
        path = path.removeprefix("Z:").replace("\\", "/")
    try:
        return Path(path).relative_to(Path.cwd()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def write_header_list(path: Path, target: Path, headers: list[str]) -> None:
    lines = [f"{target.as_posix()}:", *(header.replace(" ", "\\ ") for header in headers)]
    path.write_text(" \\\n  ".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    arguments = argparse.ArgumentParser(description="Compile or assemble one source file.")
    arguments.add_argument("compiler", type=Path, help="the folder of the compiler's version")
    arguments.add_argument("source", type=Path)
    arguments.add_argument("target", type=Path)
    arguments.add_argument("--flags", type=Path, help="a file with the compiler's own flags")
    arguments.add_argument("--data", type=Path, help="the folder a .s file names binaries from")
    options = arguments.parse_args()
    compile_source(options.compiler, options.source, options.target,
                   shlex.split(options.flags.read_text(encoding="utf-8")), options.data)


if __name__ == "__main__":
    run(main)
