"""Step 2 of the build: compile or assemble one source file, and record which headers it read.

The compiler is the original one, Metrowerks CodeWarrior, a Windows program. wibo runs it elsewhere. It writes the
headers as Windows paths, so this step rewrites that list for ninja, which compiles the file again when one changes.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path


def run_tool(program: Path, arguments: list[str], folder: Path | None = None) -> str:
    """Run one of the Metrowerks programs and return what it printed. Exit with its message when it fails."""
    command = [str(program), *arguments]
    if os.name != "nt":
        command.insert(0, str(program.parents[3] / "wibo"))         # toolchain/mwccarm/2.0/sp1p5/mwccarm.exe
    environment = {**os.environ, "MWCIncludes": ".", "MWLibraries": "."}     # the programs warn when these are not set
    result = subprocess.run(command, cwd=folder, env=environment, capture_output=True, text=True, errors="replace")
    output = (result.stdout + result.stderr).strip()
    if result.returncode:
        sys.exit(output or f"{program.name} failed without a message (exit code {result.returncode}).")
    return output


def compile_c(compiler: Path, source: Path, target: Path, flags: list[str]) -> None:
    output = run_tool(compiler / "mwccarm.exe", [*flags, "-MD", "-gccdep", "-c", source.as_posix(), "-o",
                                                 target.as_posix()])
    if output:
        print(output)                                               # warnings
    headers_file = target.with_suffix(".d")
    headers = re.findall(r"^\t(.*?) \\?$", headers_file.read_text(encoding="latin-1"), re.M)
    write_header_list(headers_file, target, [local_path(header) for header in headers])


def assemble(compiler: Path, source: Path, target: Path, flags: list[str], data_folder: Path) -> None:
    """Assemble a .s file. The assembler reads an included binary as text and damages it, so its bytes are written
    into a copy of the source first."""
    included = []

    def bytes_of(line: re.Match) -> str:
        path, start, size = data_folder / line[1], int(line[2], 0), int(line[3], 0)
        included.append(path.as_posix())
        contents = path.read_bytes()[start:start + size]
        rows = [contents[index:index + 16] for index in range(0, len(contents), 16)]
        return "\n".join("\t.byte " + ", ".join(f"0x{byte:02x}" for byte in row) for row in rows)

    text = re.sub(r'^\s*\.incbin\s+"([^"]+)",\s*(\w+),\s*(\w+)', bytes_of, source.read_text(encoding="utf-8"),
                  flags=re.M)
    copy = target.with_suffix(".s")
    copy.write_text(text, encoding="utf-8", newline="\n")
    run_tool(compiler / "mwasmarm.exe", [*flags, copy.as_posix(), "-o", target.as_posix()])
    write_header_list(target.with_suffix(".d"), target, included)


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
    arguments.add_argument("--data", type=Path, help="the folder a .s file names binaries from")
    separator = sys.argv.index("--")                                # the compiler's own flags come after it
    options, flags = arguments.parse_args(sys.argv[1:separator]), sys.argv[separator + 1:]
    if options.source.suffix == ".s":
        assemble(options.compiler, options.source, options.target, flags, options.data)
    else:
        compile_c(options.compiler, options.source, options.target, flags)


if __name__ == "__main__":
    main()
