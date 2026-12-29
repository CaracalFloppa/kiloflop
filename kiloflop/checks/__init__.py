"""`ninja check`: eleven questions about the game. CHECKS lists them, and each one is answered in the file of its name.

A check only reads. It gets a `Tree` (tree.py), which gives it the files of the game and keeps a list of those it asked
for: ninja runs the check again when one of them changes. It returns a `Report`, and there are five results:

    passed      it found nothing
    failed      it found these problems
    counted     it found problems, but the game's config has it under `count_only`, so it doesn't fail
    skipped     it can't be answered here, for this reason. A check that found nothing to look at is one of these
    broken      the check itself stopped with an error. That counts as failed

run.py runs one check and writes its result to `build/check/<name>.json`. report.py prints all as a table, every
time, and fails if one failed. To add a check, write its file and add its row here.

An exception to a rule stands in the code it is about, at the end of the line or in a comment above it, with its reason:

    // source-ok: the original is assembly, too
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Report:
    looked_at: int                                      # how many things. Of nothing, no check can say that it passed
    summary: str = ""                                   # what they were, for the table
    problems: list[str] = field(default_factory=list)   # each says where, what is wrong, and what to do


class Skipped(Exception):
    """Raised by a check that can't be answered here. The text says why: "needs your ROM"."""


@dataclass(frozen=True)
class Check:
    name: str                           # its file in this folder, too
    sentence: str                       # what is true when it passes
    subject: str                        # what it looks at, for when there is none
    after: tuple[str, ...] = ()         # the steps of the build whose results it reads (graph.py), if they can run
    needs_rom: bool = False
    of_each_version: bool = False       # whether `ninja VERSION-check` has it. The others are about the source

    def function(self) -> Callable:
        """The `check` function of its file. Only the check that runs loads its file."""
        from importlib import import_module
        return import_module(f"kiloflop.checks.{self.name}").check


OWN_SOURCES = "sources that `own_code` in kiloflop.toml names"

CHECKS = (
    Check("modules", "Every ARM9 module, the ARM7 program and the ROM are the original's, byte for byte.",
          "modules in dsd's config", after=("link", "arm7", "rom"), needs_rom=True,
          of_each_version=True),
    Check("symbols", "Every name in symbols.txt and every reference in relocs.txt is as in the game.",
          "names in symbols.txt", after=("link", "arm7"), needs_rom=True, of_each_version=True),
    Check("addresses", "No address of code or data is written as a number, so all of it can move.",
          "objects, or sources of the project", after=("link",), of_each_version=True),
    Check("gcc", "The game's own code compiles with GCC, and the GCC build links.", OWN_SOURCES,
          after=("gcc",)),
    Check("format", "clang-format would change nothing.", OWN_SOURCES),
    Check("lint", "clang-tidy has nothing to say about the game's own code.", OWN_SOURCES, after=("lint",)),
    Check("source", "The game's own code is C++ as its developers could have written it.", OWN_SOURCES),
    Check("names", "symbols.txt and the file of names agree, every name has an entry, and no replaced word is back.",
          "names and files to compare"),
    Check("libraries", "vendor/ has the right versions, and every library file is what its recipe makes.",
          "library files with a recipe"),
    Check("data", "Every data file of the game that is decoded builds back to the same bytes.",
          "data files in the unpacked ROM", needs_rom=True),
    Check("docs", "Links between documents work, and no file has the marks of an unfinished merge.",
          "files that git lists"),
)
NEVER_COUNTED = ("modules", "symbols", "source", "names")      # they say whether the code is the game's
