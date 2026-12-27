"""Matching: `kiloflop match` helps with the work on one function. docs/matching.md is for the people who do it.

Nothing else of Kiloflop needs this folder. It reads the unpacked ROM and dsd's text files, and uses the build's steps
for a single source as `kiloflop diff` does. capstone, which decodes the instructions, is only needed here.

The files, by command:

    cli.py           the commands and their options
    rom.py           what is at each address of the original, and what refers to what: every command starts here
    code.py          the instructions of a function, taken apart
    overview.py      list: what has no source yet
    listing.py       show: a function, short enough to read
    similar.py       near: twins, and functions that share much of their code
    tables.py        data: tables and texts as C++, with the types that
    pointers.py        follow from how the code reads them
    switch.py        switch: functions that only turn numbers into another
    attempts.py      compare and try: compile and report, with
    trial.py           one function compiled from any text,
    score.py           differences by their kind,
    forms.py           choices in a text, the places of locals, and the search, and
    definition.py      where a function stands in a source
    claim.py         claim: the config that says which source has what, and
    layout.py          the entries of a delinks.txt
"""
