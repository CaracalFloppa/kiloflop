"""The commands of `kiloflop match`. Each loads its own part only when it runs."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
from textwrap import dedent

from kiloflop.errors import UserError
from kiloflop.game import Game

FUNCTION = "its name in the source or in symbols.txt, a part of that, or its address: 0x0218d204"
IN_SOURCE = "Chicken::lay, or Chicken::lay=0x0218d204 while the ROM's function has no name yet"


def add_arguments(match: argparse.ArgumentParser) -> None:
    match.formatter_class = argparse.RawDescriptionHelpFormatter
    match.description = dedent("""\
        Help with the work on one function, from the ROM's instructions to a source that matches:

            kiloflop match list                             what has no source yet, and what is easy
            kiloflop match show 0x0218d204                  read it
            kiloflop match near 0x0218d204                  is there one like it that has a source?
            kiloflop match data 0x0218d204                  its tables and texts, as C++
            kiloflop match compare chicken.cpp Chicken::lay=0x0218d204
            kiloflop match try chicken.cpp Chicken::lay=0x0218d204 --locals
            kiloflop match claim chicken.cpp Chicken::lay=0x0218d204
    """)
    match.epilog = "docs/matching.md goes through one function with all of them."
    commands = match.add_subparsers(metavar="COMMAND", required=True)

    def add(name: str, run, text: str, description: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=text, description=dedent(description),
                                      formatter_class=argparse.RawDescriptionHelpFormatter)
        command.add_argument("--version", default="", help="of this [[version]] in kiloflop.toml")
        command.set_defaults(run=lambda game, options: run(game.in_version(options.version), options))
        return command

    command = add("list", run_list, "list the functions that have no source yet", """\
        List the functions that have no source yet: first those that are the same code as one that has, then those with
        nothing in the way, then those that need a table, a text or another function first.""")
    command.add_argument("beside", metavar="SOURCE", type=Path, nargs="?",
                         help="only those around this source's functions in the ROM, which may belong to it")
    command.add_argument("--all", action="store_true", help="not only the first 20 of each kind")

    command = add("show", run_show, "print a function of the ROM, short enough to read", """\
        Print a function of the ROM. A paragraph is a piece of code that is only entered at its start, and a line ends
        with each call. Constants stand where they are read, by name or as text. `r0 = s8 r1` cuts r1 to an s8.""")
    command.add_argument("function", metavar="FUNCTION", help=FUNCTION)

    command = add("near", run_near, "find functions that are made like this one", """\
        Find functions that are made like this one. Twins are the same code but for what they call and read, and the
        differences are listed: with them, the source of one becomes the source of the other. The rest is sorted by the
        share of this function's code that they have as well.""")
    command.add_argument("function", metavar="FUNCTION", help=FUNCTION)

    command = add("data", run_data, "print the tables and texts that a function reads, as C++", """\
        Print the tables and texts that a function reads, as C++, and the lines for delinks.txt. The types come from how
        the whole game reads them. What is a guess stands under "Not sure".""")
    command.add_argument("function", metavar="FUNCTION", help=FUNCTION)
    command.add_argument("last", metavar="LAST", nargs="?",
                         help="another one: then it is about all functions from the first to this")

    command = add("switch", run_switch, "write a function that only turns numbers into another, as C++", """\
        Write a function that only turns numbers into another number, as C++: nested switches, with the cases in the
        ROM's order. It takes no function that calls another, reads a table or writes to memory.""")
    command.add_argument("function", metavar="FUNCTION", help=FUNCTION)
    command.add_argument("--names", action="append", default=[], metavar="WHAT=HEADER",
                         help="write numbers by the enumerators in a header: a0=include/item_ids.hpp for the first "
                              "argument, result=... for what it returns. Can be repeated")

    command = add("compare", run_compare, "say how a function in a source differs from the ROM's", """\
        Compile the source and compare one function of it with the ROM's. Below the instructions it says of what kind
        the differences are, and what to try for that. The game's config doesn't have to know yet that the source has
        the function.""")
    command.add_argument("source", metavar="SOURCE", type=Path, help="of the game: src/farm/chicken.cpp")
    command.add_argument("function", metavar="FUNCTION", help=IN_SOURCE)

    command = add("try", run_try, "compile many forms of a function, and find the nearest", """\
        Compile many forms of a function, and list the nearest ones. Write the function into a file of its own, with
        choices in it:

            void Chicken::lay(@{int@|short@} count)
            {
                @{nest->eggs += count;@|nest->eggs = nest->eggs + count;@}
            }

        Choices with the same name, as in @type{int@|short@}, go together. If there are more forms than --most, the
        search goes on from the best ones. The source stays as it is, and the nearest form is written to
        build/match/.""")
    command.add_argument("source", metavar="SOURCE", type=Path, help="of the game: src/farm/chicken.cpp")
    command.add_argument("function", metavar="FUNCTION", help=IN_SOURCE)
    command.add_argument("forms", metavar="FILE", type=Path, nargs="?",
                         help="the file with the function. Without one, it is taken from the source")
    command.add_argument("--locals", action="store_true", help="also try where and in which order the local variables "
                                                               "are declared, which decides the registers")
    command.add_argument("--most", type=positive, default=300, help="how many forms to compile at most (300)")
    command.add_argument("--jobs", "-j", type=positive, default=min(4, os.cpu_count() or 1), help="how many at a time "
                                                                                             "(%(default)s)")
    command.add_argument("--keep", action="store_true", help="put a form that matches into the source")

    command = add("claim", run_claim, "write into the game's config that a source has a function", """\
        Write into the game's config that a source has these functions, and the tables and texts that they read. What
        matches is built from the source from then on. What doesn't match yet is shown by `kiloflop diff` and objdiff,
        and the build keeps the ROM's copy. Claim it again when it matches. The config only changes if the whole source
        matches with it.""")
    command.add_argument("source", metavar="SOURCE", type=Path, help="of the game: src/farm/chicken.cpp")
    command.add_argument("functions", nargs="+", metavar="FUNCTION", help=IN_SOURCE)


def positive(text: str) -> int:
    number = int(text)
    if number < 1:
        raise ValueError(text)
    return number


def run_list(game: Game, options: argparse.Namespace) -> None:
    from kiloflop.matching.overview import show_open
    from kiloflop.matching.rom import Rom
    print(show_open(Rom(game), options.beside, options.all))


def run_show(game: Game, options: argparse.Namespace) -> None:
    from kiloflop.matching.listing import show_function
    from kiloflop.matching.rom import Rom
    rom = Rom(game)
    print(show_function(rom, rom.find(options.function)))


def run_near(game: Game, options: argparse.Namespace) -> None:
    from kiloflop.matching.rom import Rom
    from kiloflop.matching.similar import show_similar
    rom = Rom(game)
    print(show_similar(rom, rom.find(options.function)))


def run_data(game: Game, options: argparse.Namespace) -> None:
    from kiloflop.matching.rom import Rom
    from kiloflop.matching.tables import show_data
    rom = Rom(game)
    print(show_data(rom, rom.find(options.function), rom.find(options.last) if options.last else None))


def run_switch(game: Game, options: argparse.Namespace) -> None:
    from kiloflop.matching.rom import Rom
    from kiloflop.matching.switch import read_enumerators, show_switch
    names = {}
    for each in options.names:
        what, _, header = each.partition("=")
        if what not in ("a0", "a1", "a2", "a3", "result") or not Path(header).is_file():
            raise UserError(f"--names {each} doesn't say what gets names, or there is no such header.",
                            "Write --names a0=include/item_ids.hpp, with a0 to a3 or result.")
        names[what] = read_enumerators(Path(header))
    rom = Rom(game)
    print(show_switch(rom, rom.find(options.function), names))


def run_compare(game: Game, options: argparse.Namespace) -> None:
    from kiloflop.matching.attempts import show_comparison
    show_comparison(game, options.source, options.function)


def run_try(game: Game, options: argparse.Namespace) -> None:
    from kiloflop.matching.attempts import try_forms
    try_forms(game, options.source, options.function, options.forms, options.locals, options.most,
              options.jobs, options.keep)


def run_claim(game: Game, options: argparse.Namespace) -> None:
    from kiloflop.matching.claim import claim
    claim(game, options.source, options.functions)
