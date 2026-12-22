# Kiloflop

Kiloflop builds matching decompilations of Nintendo DS games. A matching decompilation is source code that the
game's original compiler turns into the very same bytes as the game. Kiloflop compiles that source, links it, compares
every byte with your own copy of the game, and says which function is wrong when they differ.

A game's repository holds its source and its config. Kiloflop holds everything that is the same for every game.

## Build a game

You need Python 3.11 or later, git, and your own dump of the game. It works on Windows and on Linux, from Ubuntu 24.04,
Debian 13 or Fedora 40 on. In the game's repository:

```
python -m venv .venv && . .venv/bin/activate        # Windows: python -m venv .venv, then .venv\Scripts\activate
pip install -r requirements.txt                     # Kiloflop, in the version this game uses, and ninja
kiloflop setup path/to/your/dump.nds                # the compilers, the libraries' sources, the unpacked ROM
ninja                                               # builds the game and compares it with the ROM
```

`ninja` ends without an error when every byte matches. Change a function and run it again: it takes a few seconds,
because only what depends on your change is built again. `ninja check` asks more: whether the names, the documents and
the code itself are in order, too.

Without a dump you can still work on names and documents. `kiloflop setup --without-rom` gets the rest, and `ninja
check` runs every check that needs no ROM.

| Command | What it does |
| --- | --- |
| `ninja` | Builds the game and compares it with the ROM |
| `ninja check` | Ten checks, from the bytes to the documents: [docs/checks.md](docs/checks.md) |
| `ninja rom` | Packs `build/<game>.nds`, also when you have changed the game on purpose |
| `ninja gcc` | Builds the game with GCC: [docs/checks.md](docs/checks.md#the-gcc-build) |
| `kiloflop diff FILE [FUNCTION]` | Shows how a source, or one function of it, differs from the original |
| `kiloflop setup [ROM]` | Gets what is missing or out of date. Safe to run again at any time |
| `kiloflop library FILE` | Records a change you made to a library's file: [docs/config.md](docs/config.md) |

## Read the code

Start with `kiloflop/graph.py`: it names every step of the build in order. Then read the steps:

| Step | File | What it does |
| --- | --- | --- |
| 1 | `build/place.py` | Says where each source's code and data go |
| 2 | `build/compile.py` | Runs the original compiler on one source |
| 3 | `build/fit.py` | Gives the parts of the compiled object their places in the game |
| 4 | `build/split.py` | Cuts what has no source yet out of the ROM |
| 5 | `build/script.py` | Writes the linker script: the order of all objects |
| 6 | `build/link.py` | Joins everything into the game's modules |
| 7 | `build/compare.py` | Compares each module with the ROM's |
| | `build/arm7.py` | Rebuilds the program of the DS's second CPU |
| | `build/rom.py` | Packs the ROM |

Two more folders are laid out the same way, each with its parts listed in its `__init__.py`: `checks/`, with a file for
each check of `ninja check`, and `gcc/`, the build with GCC.

They use `game.py` (a game's settings), `tools.py` (running dsd and the compiler), and `formats/` (dsd's text files and
object files). `cli.py` lists the commands. `setup/__init__.py` names the parts of setup in order, the way `graph.py`
does for the build, and `diff.py` is `kiloflop diff`. `codecs/` reads and writes Nintendo's file formats, for a game's
own data tools.

- [docs/build.md](docs/build.md): what the build needs, and the way of one function from source to ROM
- [docs/checks.md](docs/checks.md): what each check asks, and how to write an exception
- [docs/config.md](docs/config.md): every setting of a game

`python -m unittest discover -s tests` runs the tests. They need ninja, but no compiler and no ROM.

Kiloflop is under the MIT licence. [NOTICE.md](NOTICE.md) names the programs it runs.
