# What the licence covers

Everything in this repository is our own work, under the MIT licence in `LICENSE`.

Kiloflop downloads or runs programs that are not part of it and keep their own licences:

| Program | What it does here |
| --- | --- |
| [ds-decomp](https://github.com/AetiasHax/ds-decomp) (`dsd`) | Splits the ROM, writes the linker script, packs the ROM |
| [wibo](https://github.com/decompals/wibo) | Runs the Windows compiler and linker on Linux and macOS |
| [ninja](https://ninja-build.org) | Runs the steps of the build |
| [objdiff](https://github.com/encounter/objdiff) | Compares two objects, for `kiloflop diff` |
| [clang-format and clang-tidy](https://clang.llvm.org) | Check the layout and the quality of the code |
| [PyYAML](https://pyyaml.org) | Reads YAML files |
| [GCC and GNU Binutils](https://gcc.gnu.org) | Compile and link the GCC build. You install these yourself |
| Metrowerks CodeWarrior for Nintendo DS | The compiler, assembler and linker the games were built with |

The build graph follows the idea of [dtk-template](https://github.com/encounter/dtk-template) and of the
[Phantom Hourglass decompilation](https://github.com/zeldaret/ph), both CC0: one script writes `build.ninja`, and
ninja does the rest. None of their code is here.
