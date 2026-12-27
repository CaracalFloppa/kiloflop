"""The library headers as GCC and clang can read them: copies in `build/gcc/include`, which they search first.

Most library headers work as they are. NitroSDK's and Metrowerks' were only ever read by the original compiler, which
accepts some things that C++ does not allow. EDITS lists each place, with what is wrong there.
"""
from __future__ import annotations

import argparse
import hashlib
import re
from collections.abc import Iterator
from pathlib import Path

from kiloflop.errors import run
from kiloflop.files import write_if_changed
from kiloflop.game import Game

ENCODING = "latin-1"                    # gives every byte back as it was
EVERY_MSL_HEADER = "every header of the C and C++ library"
MSL_MARKER = "mslconfig"                # the folder with this file is Metrowerks' library, MSL

# (the header, what to look for, what to write instead)
EDITS = [
    # A register read as a struct. C++ can't copy a volatile struct.
    *((header, r"return \*\(volatile (\w+) \*\)", r"return *(\1 *)")
      for header in ("nitro/gx/gx.h", "nitro/gx/g2.h", "nitro/gx/gx_bgcnt.h")),
    # A variable in a function that games hardly call. With `extern`, objects don't each get one.
    ("nitro/gx/gx.h", r"\bstatic vu32 vblank_count;", "extern vu32 vblank_count;"),
    # A struct and its typedef have one name, but differ in `volatile`.
    ("nitro/os/common/spinLock.h", r"typedef volatile struct OSLockWord", "typedef struct OSLockWord"),

    # MSL has its own answer for GCC, for systems where it runs on top of GCC's library. Here it must not know.
    (EVERY_MSL_HEADER, r"\b__GNUC__\b", "KILOFLOP_NOT_GCC"),
    (EVERY_MSL_HEADER, r"\bdefined *\(?__arm\b\)?", "defined(__arm__)"),
    *((header, r"\b__MWERKS__\b", "KILOFLOP_MWERKS") for header in (MSL_MARKER, "wchar_t.h")),
    # A name that depends on a template parameter is a template only if one says so.
    (EVERY_MSL_HEADER, r"(?<!template )\b(\w+)::rebind<", r"\1::template rebind<"),
    # A class uses the private members of its base.
    ("vector",
     r"(\n\ttypedef (__vec_deleter_helper<T, typename Metrowerks::add_reference<Allocator>::type>) helper;\n)",
     r"\1\tfriend class \2;\n"),
    # An array without a size and without `extern`, which GCC takes for a definition.
    ("cmath", r"(?m)^(\s*)(_MSL_IMP_EXP _INT32 __\w+\[\];)", r"\1extern \2"),
    # `friend class` with a typedef, a friend that is not declared yet, and a template parameter with the name of the
    # one around it.
    (EVERY_MSL_HEADER, r"\bfriend class (iterator|const_iterator);", r"friend \1;"),
    ("iterator", r"(?m)^\s*friend difference_type operator-<Cast>\(.*\);[ \t]*$", ""),
    ("algorithm", r"\ttemplate <class T>\n\tunsigned operator\(\)\(T x\) const",
     "\ttemplate <class U>\n\tunsigned operator()(U x) const"),
]


def headers_to_copy(game: Game) -> Iterator[tuple[str, Path]]:
    """The headers EDITS is about, each with the file the original compiler reads for that name."""
    folders = [game.root / folder for folder in include_folders(game.compile_settings("").flags)]
    msl = next((folder for folder in folders if (folder / MSL_MARKER).is_file()), None)
    names = {header for header, _, _ in EDITS}
    if msl:
        names |= {path.name for path in msl.iterdir() if path.is_file() and path.suffix != ".md"}
    for name in sorted(names):
        path = next((folder / name for folder in folders if (folder / name).is_file()), None)
        if path:
            yield name, path


def include_folders(flags: list[str]) -> list[str]:
    return [flags[index + 1] for index, flag in enumerate(flags) if flag in ("-i", "-ir")]


def write_headers(game: Game, target: Path) -> tuple[str, list[str]]:
    """Write the copies into a folder. Returns a hash of them all, and the edits that found nothing to change."""
    unused, digest = set(range(len(EDITS))), hashlib.sha256()
    for name, path in headers_to_copy(game):
        is_msl = (path.parent / MSL_MARKER).is_file()
        text = path.read_text(encoding=ENCODING)
        for index, (header, wrong, right) in enumerate(EDITS):
            if header == name or header == EVERY_MSL_HEADER and is_msl:
                text, count = re.subn(wrong, right, text)
                if count:
                    unused.discard(index)
        write_if_changed(target / name, text.encode(ENCODING))
        digest.update(text.encode(ENCODING))
    if unused == set(range(len(EDITS))):        # none of these libraries
        unused = set()
    return digest.hexdigest(), [f"{EDITS[index][0]} needs this edit: {EDITS[index][1]}" for index in sorted(unused)]


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("stamp", type=Path, help="a file to rewrite when a header changed")
    stamp = arguments.parse_args().stamp
    game = Game.load(Path.cwd())
    digest, unused = write_headers(game, game.build / "gcc" / "include")
    for edit in unused:
        print(f"Nothing in {edit}  (That is fine if GCC reads the headers: each NitroSDK is a little different.)")
    write_if_changed(stamp, digest)


if __name__ == "__main__":
    run(main)
