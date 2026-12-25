"""Compile one of the game's own sources with GCC.

This step does not fail when GCC does. It writes GCC's errors to a file beside the object, and link.py collects them.
"""
from __future__ import annotations

import argparse
import re
import shlex
import subprocess
from pathlib import Path

from kiloflop.build.compile import write_header_list
from kiloflop.errors import run
from kiloflop.gcc.version import GCC, missing_gcc

TARGET = ["-mcpu=arm946e-s", "-marm", "-mfloat-abi=soft"]
# How the original compiler was set, or always is, and GCC is not.
SAME_LANGUAGE = ["-fsigned-char", "-fno-short-enums", "-fshort-wchar", "-fno-exceptions", "-fno-rtti", "-nostdinc",
                 "-include", (Path(__file__).parent / "prefix.hpp").as_posix()]
CPP = ["-x", "c++", "-std=gnu++98"]
C = ["-x", "c", "-std=gnu99"]
GCC_ONLY = [
    "-O2", "-w", "-fmax-errors=5", "-fno-diagnostics-show-caret",
    # The game's code does things C++ leaves undefined, which worked with the original compiler. GCC may not use them.
    "-fno-strict-aliasing", "-fno-aggressive-loop-optimizations", "-fno-delete-null-pointer-checks",
    # The game has nothing to unwind with, and it never exits.
    "-fno-unwind-tables", "-fno-asynchronous-unwind-tables",
    "-ffunction-sections", "-fdata-sections",           # the linker places or leaves out each by itself
]
GCC_ONLY_CPP = ["-Wno-template-body", "-fpermissive", "-fno-threadsafe-statics", "-fno-use-cxa-atexit"]


def language_flags(source: str, flags: list[str], headers: str = "build/gcc/include") -> list[str]:
    """The include folders and definitions of the original compiler's flags, in the way that GCC and clang take them.
    Its other flags are about the code it makes. `headers` is the folder headers.py wrote."""
    translated = [*(C if source.endswith(".c") else CPP), *SAME_LANGUAGE, "-I", headers]
    for flag, value in zip(flags, [*flags[1:], ""], strict=True):
        if flag in ("-i", "-ir"):
            translated += ["-I", value]
        elif flag == "-include":
            translated += ["-include", value]
        elif flag.startswith("-D"):
            translated.append(flag)
    return translated


def gcc_flags(source: str, flags: list[str], headers: str = "build/gcc/include") -> list[str]:
    language = language_flags(source, flags, headers)
    return [*TARGET, *language, *GCC_ONLY, *([] if source.endswith(".c") else GCC_ONLY_CPP)]


def compile_with_gcc(source: Path, target: Path, flags: list[str]) -> str:
    """Compile, and list the headers for ninja. Returns GCC's errors, if any."""
    headers = target.with_suffix(".d")
    headers.unlink(missing_ok=True)
    result = subprocess.run([GCC, *flags, "-MD", "-MF", headers, "-c", source, "-o", target], capture_output=True,
                            text=True, encoding="utf-8", errors="replace")
    if not headers.exists():            # one is missing. ninja gets its name, and runs this again until it is there
        missing = re.findall(r"error: (\S+): No such file", result.stderr)
        write_header_list(headers, target, [source.as_posix(), *missing])
    if not result.returncode:
        return ""
    return "\n".join(line for line in result.stderr.splitlines() if " error: " in line) or result.stderr


def main() -> None:
    arguments = argparse.ArgumentParser(description="Compile one source with GCC.")
    arguments.add_argument("version", type=Path, help="the file that says which GCC there is")
    arguments.add_argument("source", type=Path)
    arguments.add_argument("target", type=Path)
    arguments.add_argument("--flags", type=Path, help="a file with GCC's flags")
    options = arguments.parse_args()
    if missing_gcc(options.version):
        write_header_list(options.target.with_suffix(".d"), options.target, [])
        errors = ""                     # link.py says it, once and not for each source
    else:
        errors = compile_with_gcc(options.source, options.target,
                                  shlex.split(options.flags.read_text(encoding="utf-8")))
    options.target.with_suffix(".errors").write_text(errors, encoding="utf-8")
    options.target.touch()


if __name__ == "__main__":
    run(main)
