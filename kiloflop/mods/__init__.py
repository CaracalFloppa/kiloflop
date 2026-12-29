"""Mods: `kiloflop mod` puts new code into a game that is already built. docs/mods.md is for the people who write one,
and docs/design.md says why it works this way.

The files, in the order they are used:

    description.py   read mod.json, and say which of the mod's sources take part
    declarations.py  find what the sources declare: MOD_REPLACES, MOD_SHARES, MOD_SUBCLASS
    names.py         C++'s names for functions in objects, and what a replaced function is called afterwards
    headers.py       declare the game's own version of each replaced function beside the function
    compile.py       compile the mod's sources, with the original compiler or with GCC
    addresses.py     stop at addresses that a mod has as numbers
    objects.py       replace, share and subclass: rename things in copies of the game's objects
    memory.py        say where the mod's code and data go
    overlays.py      the same for overlays that the game doesn't have
    with_gcc.py      compile and link the game's own code with GCC, for --gcc
    arm7.py          the same for the program of the second CPU
    build.py         all of it, one after the other
"""
