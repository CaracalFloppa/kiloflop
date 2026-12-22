"""`ninja check`: ten questions about the game. CHECKS lists them, and each one is answered in the file of its name.

A check only reads. It gets a `Tree` (tree.py), which gives it the files of the game and keeps a list of those it asked
for: ninja runs the check again when one of them changes. It returns a `Report`, and there are four results:

    passed      it found nothing
    failed      it found these problems
    skipped     it can't be answered here, for this reason
    broken      the check itself stopped with an error. That counts as failed

run.py runs one check and writes its result to `build/check/<name>.json`. report.py prints all ten as a table, every
time, and fails if one failed. To add a check, write its file and add its row here.

An exception to a rule stands in the code it is about, at the end of the line or in a comment above it, with its reason:

    // source-ok: the start-up code has to know this address
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Report:
    summary: str                                        # what was looked at, for the table
    problems: list[str] = field(default_factory=list)   # each says where, what is wrong, and what to do


class Skipped(Exception):
    """Raised by a check that can't be answered here. The text says why: "needs your ROM"."""


@dataclass(frozen=True)
class Check:
    name: str                           # its file in this folder, too
    sentence: str                       # what is true when it passes
    after: tuple[str, ...] = ()         # the steps of the build whose results it reads (graph.py)
    needs_rom: bool = False

    def function(self) -> Callable:
        """The `check` function of its file. Only the check that runs loads its file."""
        from importlib import import_module
        return import_module(f"kiloflop.checks.{self.name}").check


CHECKS = (
    Check("modules", "Every ARM9 module, the ARM7 program and the ROM are the original's, byte for byte.",
          after=("link", "arm7", "rom"), needs_rom=True),
    Check("symbols", "Every name in symbols.txt is at its address in the linked game.",
          after=("link",), needs_rom=True),
    Check("gcc", "The game's own code compiles with GCC, and the GCC build links.", after=("gcc",)),
    Check("format", "clang-format would change nothing."),
    Check("lint", "clang-tidy has nothing to say about the game's own code.", after=("lint",)),
    Check("source", "The game's own code is C++ as its developers could have written it."),
    Check("names", "symbols.txt and the file of names agree, and no replaced word is back."),
    Check("libraries", "Every file made from a library's source is what its recipe makes."),
    Check("data", "Every data file of the game that is decoded builds back to the same bytes.", needs_rom=True),
    Check("docs", "Links between documents work, and no file has the marks of an unfinished merge."),
)
