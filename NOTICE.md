# What the license covers

Everything in this repository is our own work, under the MIT license in `LICENSE`.

Kiloflop downloads or runs programs that are not part of it and keep their own licenses:

| Program | What it does here |
| --- | --- |
| [ds-decomp](https://github.com/AetiasHax/ds-decomp) (`dsd`) | Splits the ROM, writes the linker script, packs the ROM |
| [wibo](https://github.com/decompals/wibo) | Runs the Windows compiler and linker on Linux |
| [ninja](https://ninja-build.org) | Runs the steps of the build |
| [objdiff](https://github.com/encounter/objdiff) | Compares objects, for `kiloflop diff` and `ninja progress` |
| [clang-format and clang-tidy](https://clang.llvm.org) | Check the layout and the quality of the code |
| [PyYAML](https://pyyaml.org) | Reads YAML files |
| [GCC and GNU Binutils](https://gcc.gnu.org) | Compile and link the GCC build. You install these yourself |
| [Capstone](https://www.capstone-engine.org) | Decodes instructions, for `kiloflop match`. Only installed if you ask for it |
| Metrowerks CodeWarrior for Nintendo DS | The compiler, assembler and linker the games were built with |

A ROM made by `kiloflop mod --gcc` with `-mthumb` among GCC's flags contains a part of GCC's runtime library, libgcc: the
functions `__gnu_thumb1_case_...`, which Thumb code calls for a `switch`. Kiloflop doesn't have them. The build takes them
from the GCC you installed. libgcc is under the GNU General Public License, version 3 or later, with the
[GCC Runtime Library Exception](https://www.gnu.org/licenses/gcc-exception-3.1.html), version 3.1. No other build that
Kiloflop makes has code of GCC's own library in it.

The build graph follows the idea of [dtk-template](https://github.com/encounter/dtk-template) and of the
[Phantom Hourglass decompilation](https://github.com/zeldaret/ph), both CC0: one script writes `build.ninja`, and
ninja does the rest. None of their code is here.

The linker scripts that Kiloflop writes (`kiloflop/build/arm7.py` and `kiloflop/build/script.py`) follow the layout of
NitroSDK's own template. The order of the sections and the names that start with `SDK_` are Nintendo's, because
NitroSDK's start-up code reads them.
