"""The game's own code, compiled by a modern GCC: `ninja gcc` makes `build/<game>-gcc.nds`.

This ROM doesn't match and isn't meant to. It proves that the source is real C++ and not something only the
original compiler accepts, and it is what a mod can be built with. The steps are a second branch of the graph:

    headers      copy the library headers, with changes where GCC can't read them     build/gcc/include/
    compile      run GCC on each of the game's own sources                            build/gcc/obj/<source>.o
    link         join these with the objects of the libraries, which the original     build/gcc/build/<module>.bin
                 compiler made, by a translation of the original linker's script
    rom          pack the modules into a ROM, as build/rom.py does

clang-tidy reads the source through the same headers and settings (checks/lint.py).
"""
