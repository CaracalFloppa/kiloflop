# Kiloflop

Kiloflop builds matching decompilations of Nintendo DS games. A matching decompilation is source code that the
game's original compiler turns into the very same bytes as the game. Kiloflop compiles that source, links it, compares
every byte with your own copy of the game, and says which function is wrong when they differ.

A game's repository holds its source and its config. Kiloflop holds everything that is the same for every game. It is
for games of the DS: the extra programs of a game that was enhanced for the DSi (`arm9i`, `arm7i`) are not built.

## Build a game

You need Python 3.11 or later, git, and your own dump of the game. It works on PCs with an Intel or AMD processor
(x86-64), on Windows and on Linux: Arch, Ubuntu 24.04, Debian 13, Fedora 40, or later.

- On Arch: `sudo pacman -S python git`
- On Ubuntu or Debian: `sudo apt install python3-venv git`

In the game's repository:

```
python3 -m venv .venv && . .venv/bin/activate       # Windows: python -m venv .venv, then .venv\Scripts\activate
pip install -r requirements.txt                     # Kiloflop, in the version this game uses, and ninja
kiloflop setup path/to/your/dump.nds                # the compilers, the libraries' sources, the unpacked ROM
ninja                                               # builds the game and compares it with the ROM
```

`ninja` ends without an error when every byte matches. Change a function and run it again: it takes a few seconds,
because only what depends on your change is built again. `ninja check` asks more: whether the names, the documents and
the code itself are in order, too.

To start on a game that nobody has begun, follow [docs/start.md](docs/start.md).

Without a dump you can still work on names and documents. `kiloflop setup --without-rom` gets the rest, and `ninja
check` runs every check that needs no ROM.

| Command | What it does |
| --- | --- |
| `ninja` | Builds the game and compares it with the ROM |
| `ninja check` | Eleven checks, from the bytes to the documents: [docs/checks.md](docs/checks.md) |
| `ninja rom` | Packs `build/<game>.nds`, also when you have changed the game on purpose |
| `ninja gcc` | Builds the game with GCC: [docs/checks.md](docs/checks.md#the-gcc-build) |
| `ninja progress` | Counts what matches, and writes the files to publish |
| `kiloflop diff FILE [FUNCTION]` | Shows how a source, or one function of it, differs from the original |
| `kiloflop diff` | Compares every source like this, and lists those that differ |
| `ninja VERSION` | Builds another version of the game, if its config has one: [docs/config.md](docs/config.md#versions) |
| `kiloflop match COMMAND` | Helps with the work on one function that has no source yet: [docs/matching.md](docs/matching.md) |
| `kiloflop mod FOLDER... --out BUILD` | Builds the game with your own changes, from folders of their own: [docs/mods.md](docs/mods.md) |
| `kiloflop shift` | Builds a ROM in which all code and data lie elsewhere, to see that a mod may move them: [docs/mods.md](docs/mods.md#when-the-game-moves) |
| `kiloflop fix [FILE]` | Lays out the code as the `format` check wants it |
| `kiloflop rename OLD NEW` | Renames a function, variable or class in the sources, `symbols.txt` and the file of names |
| `kiloflop setup [ROM]` | Gets what is missing or out of date. Safe to run again at any time |
| `kiloflop library FILE` | Records a change you made to a library's file: [docs/config.md](docs/config.md) |

## Work on a game

**See your change at once.** Open the game's folder as a project in [objdiff](https://github.com/encounter/objdiff) and
choose a source. It shows the original beside yours, and a second after you save the file it shows the new difference,
also while `ninja` is running in a terminal. `ninja` wrote its project file, `objdiff.json`. Its decomp.me button makes
a scratch of a function, with the compiler, the flags and the headers filled in. `kiloflop diff` shows the same
difference in the terminal.

**Match a function.** `kiloflop match list` shows what has no source yet, and which of it is easy.
[docs/matching.md](docs/matching.md) goes from there to a function that matches.

**Find your way.** `ninja` also writes `compile_commands.json`. A code editor with an extension for
[clangd](https://clangd.llvm.org), such as VSCodium, reads it, and then "Go to definition" and "Find all references"
work, into the libraries as well.

**Give things names.** `kiloflop rename func_ov002_02123456 count_eggs`, `kiloflop rename Chicken Hen` for a class, or
`kiloflop rename Chicken::lay Chicken::lay_egg` for a member function. It replaces the word in all the project's own
code, so a local variable or a field of that name changes too. If it can't be an ordinary word, such as `count_eggs`, it
is also replaced in documents and tools. Look at `git diff` afterwards. When another class has a function `lay` as well,
it changes nothing and tells you how to rename just the one, in a code editor and then with `--symbols-only`. It refuses
a single class's field, too: the editor does that alone. Run `ninja` after it: a name that is in the way of another
stops the build.

**Show how far it is.** `ninja progress` prints the figures and writes two files to `build/progress/`: `report.json` for
[decomp.dev](https://decomp.dev), and `progress.svg`, a picture for a README. Publish them from the server that builds
the game. They are not committed, because every match changes them.

## Read the code

Start with [kiloflop/graph.py](kiloflop/graph.py): it names every step of the build in order. Then read the steps:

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
| | `build/one_source.py` | Steps 1 to 3 for one source, without ninja: for objdiff and `kiloflop diff`. `editor/alike.py` then gives the object the names that the original has |

Five more folders are laid out the same way, each with its parts listed in its `__init__.py`: `checks/`, with a file for
each check of `ninja check`, `gcc/`, the build with GCC, `mods/`, for `kiloflop mod`, `matching/`, for `kiloflop match`,
and `editor/`, the files for objdiff and code editors.

They use `game.py` and `settings.py` (a game's settings), `tools.py` (running dsd and the compiler), and `formats/`
(dsd's text files and object files). `cli.py` lists the commands. `setup/__init__.py` names the parts of setup in order,
the way `graph.py` does for the build, and `diff.py`, `fix.py`, `rename.py`, `shift.py` and `progress.py` are the
commands of those names. `codecs/` reads and writes Nintendo's file formats, for a game's own data tools: see
[docs/data.md](docs/data.md).

- [docs/start.md](docs/start.md): how to start on a new game
- [docs/build.md](docs/build.md): what the build needs, and the way of one function from source to ROM
- [docs/design.md](docs/design.md): the few rules that all of this follows, and why
- [docs/checks.md](docs/checks.md): what each check asks, and how to write an exception
- [docs/config.md](docs/config.md): every setting of a game
- [docs/data.md](docs/data.md): how to read a game's data files, and prove it on every one
- [docs/matching.md](docs/matching.md): how to write a function that matches, with `kiloflop match`
- [docs/mods.md](docs/mods.md): how to write a mod, and to build several into one ROM

`python -m unittest discover -s tests` runs the tests. They need ninja, but no compiler and no ROM. Without
capstone, those of `kiloflop match` that read instructions are skipped.

Kiloflop was written with Claude, an AI model. What says that it works is its tests and the one whole game that it
rebuilds so far, byte for byte:
[Harvest Moon DS: Island of Happiness](https://github.com/CaracalFloppa/hm-ioh-decomp).

Kiloflop is under the MIT license. [NOTICE.md](NOTICE.md) names the programs it runs.
