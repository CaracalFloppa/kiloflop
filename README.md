# Kiloflop

Kiloflop builds matching decompilations of Nintendo DS games. A matching decompilation is source code that the
game's original compiler turns into the very same bytes as the game. Kiloflop compiles that source, links it, compares
every byte with your own copy of the game, and says which function is wrong when they differ.

A game's repository holds its source and its config. Kiloflop holds everything that is the same for every game.

## Build a game

In the game's repository, with Python 3.11 or later:

```
pip install kiloflop        # the game's requirements.txt names the version to use
kiloflop graph              # writes build.ninja, the list of all steps
ninja                       # builds the game and compares it with the ROM
```

`ninja` ends without an error when every byte matches. Change a function and run it again: it takes a few seconds, because
only what depends on your change is built again. `ninja rom` packs `build/<game>.nds`, which also works for a game you
have changed on purpose.

[docs/build.md](docs/build.md) says what must be in place first.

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

They use `game.py` (a game's settings), `tools.py` (running dsd and the compiler), and `formats/` (dsd's text files and
object files).

- [docs/build.md](docs/build.md): what the build needs, and the way of one function from source to ROM
- [docs/config.md](docs/config.md): every setting of a game

`python -m unittest discover -s tests` runs the tests. They need ninja, but no compiler and no ROM.

Kiloflop is under the MIT licence. [NOTICE.md](NOTICE.md) names the programs it runs.
