# How the build works

## What the build reads

The game's repository holds its source and three kinds of settings: `kiloflop.toml`, `libraries.toml`
([config.md](config.md)), and the files of [ds-decomp](https://github.com/AetiasHax/ds-decomp) (dsd), which say what is
at each address of the game. `kiloflop setup` puts the rest in place:

| Path | What it is |
| --- | --- |
| The ROM | Your own dump of the game, at the path `kiloflop.toml` gives |
| The unpacked ROM | What `dsd rom extract` makes of it, at the path dsd's config gives |
| `toolchain/dsd` | dsd |
| `toolchain/wibo` | [wibo](https://github.com/decompals/wibo), which runs the compiler. Windows doesn't need it |
| `toolchain/objdiff-cli` | [objdiff](https://github.com/encounter/objdiff) without its window, for `kiloflop diff` and `ninja progress` |
| `toolchain/mwccarm/VERSION/` | One folder for each version of the compiler, such as `2.0/sp1p5` |
| `vendor/LIBRARY/` | The public source of each library in `libraries.toml` |
| Some files in `src/` and elsewhere | Library files that the repository has only a recipe for: [config.md](config.md#library-files-that-are-not-in-the-repository) |
| `build.ninja` | The list of all steps |

Every download is pinned. `setup/downloads.toml` has the SHA-256 of each program, and `libraries.toml` the commit of
each library. A program in `toolchain/` that is not the pinned one is replaced. A folder that setup didn't make is left
alone, with a message.

You run setup once. After that, `ninja` runs it by itself before anything else when something it reads has changed: the
config, a recipe, the version of a library or of Kiloflop.

All output goes to `build/`, but for two files at the top of the game's folder: `objdiff.json` for objdiff, and
`compile_commands.json` for code editors. Those programs look for them there. `kiloflop/editor/` writes them, with the
same objects and flags that the build has.

## From a source file to the ROM

A DS game is one main program and a number of *overlays*, parts that are loaded over each other when they are needed.
Two more parts are copied into the CPU's small fast memories, the ITCM (code) and the DTCM (data). Each of these is a
*module*.

The build has to put every function back at its original address, or nothing matches: a call holds the address of the
function it calls. As an example we follow an imaginary source, `src/farm/chicken.cpp`.

**1. Place.** dsd's `delinks.txt` says which addresses the file has, and `symbols.txt` says what is at each address.
`place.py` collects what these say about `chicken.cpp` in `build/plan/src/farm/chicken.cpp.json`. Every source has a
plan of its own, so a change to `symbols.txt` makes new objects only for the sources whose plan it changes.

**2. Compile.** `compile.py` runs the original compiler, with the version and flags the config gives, and writes
`build/obj/src/farm/chicken.cpp.o`. The compiler puts each function in a section of its own. It also lists the headers
it read, in `chicken.cpp.d`, and ninja compiles the file again when one of them changes. A `.s` file goes through the
assembler instead, and may take tables from the unpacked ROM with `.incbin`.

**3. Fit.** That object is not yet what was in the game:

- It has functions the game does not have. The original linker dropped what nothing used.
- It has copies of inline functions and class tables that other files have too. The game has one copy, from one file.
- Its parts may belong in several places, such as the main program and the ITCM.

`fit.py` applies the plan. Each part goes to its address, takes the name it has in `symbols.txt`, and is left out if
the plan does not name it and nothing that is kept uses it. The result is `build/link/src/farm/chicken.o`. There are
several, `chicken@02081234.o` and so on, when the file is in several places.

An object holds no addresses. It has the right parts in the right order, and the linker puts one after the other. So
everything is at its address only while each part has its original size: when a function gets longer, all that follows
it in the module moves, and so do the calls to it.

A function you add is in no plan. In the game's own code it is kept, after the function that is before it in the source.
(A `static` one is kept if something uses it.) In library code it is dropped, because libraries are full of functions
that the game does not use. And while a source has an entry in `delinks.txt` that is not `complete`, its new functions
are left out: what comes from the ROM can't call them.

**4. Split.** What has no source yet still has to be in the game. dsd cuts it out of the ROM as objects, called gaps
(`build/link/delinks/_dsd_gap@...`). In the same folder dsd puts the original of each source, to compare yours with in
[objdiff](https://github.com/encounter/objdiff). `split.py` gives each function in them a section of its own: objdiff
would take a call to the next function for a jump within the caller.

**5. Script.** dsd writes a linker script with every object in the order of its address. `script.py` adds the symbols
that Nintendo's own script defined, and lets modules move when one grows.

**6. Link.** The original linker writes each module to `build/link/build/` and the whole program, with its symbols, to
`build/link/game.elf`. After a small change, most of the few seconds you wait are this step. The linker is slow with
thousands of small files, so `link.py` first packs up to 200 objects into one. The linker script names their sections
accordingly, and the packs are in `build/link/packs/`.

**7. Compare.** `compare.py` compares each module with the ROM's. When they differ, it uses the symbols to name the
functions. It reports sizes and addresses first: one function that is 4 bytes longer changes thousands of addresses.

**ARM7.** The DS has a second CPU for sound, touch and wireless. Its program is Nintendo's code in every game.
`arm7.py` links it, and `compare.py` compares it too. What has no source yet comes from the ROM, as in step 4, but dsd
doesn't know this program: its layout file says [where these gaps are](config.md#the-arm7-program).

**ROM.** `ninja rom` packs the modules with the original's pictures, sounds and text. It does not need the comparison
to succeed, so it also packs a game you have changed. It always needs your dump of the game, for the ROM's header and
to say whether the result is the original game.

## One source by itself

objdiff builds a source again each time you save it, and `kiloflop diff` whenever you ask. You may be running `ninja` at
that moment. ninja keeps a record of what it has built, and two of them in one game's folder can damage that record. So
neither objdiff nor `kiloflop diff` runs ninja. `one_source.py` takes the same steps, place, compile and fit, for the
one source they want. It reads only the source and the config, and writes in a folder of its own, `build/objdiff/`. That
takes about half a second.

Its object is not quite the one that ninja makes in `build/link/`. objdiff compares references by their names, and two
names can mean the same address: a vtable has one in the source and another in `symbols.txt`, and a constant of the
linker script is a plain number in the ROM. So where a reference of yours and the original's lead to the same address,
`editor/alike.py` gives yours the original's name or number. What objdiff still shows is a real difference.

`kiloflop diff` cuts the originals out of the ROM for itself, too. objdiff shows those that `ninja` made: run it after a
change in `symbols.txt` or `delinks.txt`. While `ninja` cuts them again, about a second, objdiff may not find them.

## Another version of the game

A game can have [several versions](config.md#versions). `ninja VERSION` takes the same steps, with that version's ROM,
dsd files and flags, and writes to `build/VERSION/` what is otherwise in `build/`. The two share no file there, so a
source is compiled once for each. One `build.ninja` has the steps of all versions. A step learns which one it is for
from its option `--version`.

## What is built again

| You change | ninja runs |
| --- | --- |
| Nothing | Nothing |
| A source | Compile and fit for that source, link, compare |
| A header | Compile for every source that reads it, fit where the object changed, link, compare |
| A name in `symbols.txt` and in the source | Place, compile, fit for the sources with the name, split, script, link, compare. In `symbols.txt` alone, the name of a function no longer fits its source, and the comparison says "is in symbols.txt, but the build has nothing of that name": `kiloflop rename` changes both |
| Another line of `symbols.txt` | Place, fit for the source that has the address, split, script, link, compare. When it changes which names several sources define, fit looks at every source again |
| A line of `relocs.txt` | Split, link, compare. dsd takes from it what the parts cut from the ROM refer to. A source says that itself |
| An address range in `delinks.txt` | Setup, which writes `build.ninja` again, then the same |
| A flag in `kiloflop.toml` | Setup, then compile for the sources whose flags changed |
| A recipe in `config/libraries/`, or a library's version | Setup, which writes the library's files again, then the steps for those that changed |
| Kiloflop itself | Every step whose code changed: after an update, all of them |

A step that writes the same output as before stops the chain. A changed comment, for example, compiles one file and
goes no further. Changed flags count as a change because ninja keeps the command of every step it ran, with
the flags.

ninja goes by the times of files, and so it misses two things:

- a file that you put back with its old time, as `mv` and `cp -p` do. Save it once more. (git gives files a new time.)
- a new header that hides another one of the same name, because its folder is searched first. Run `ninja -t clean`, and
  the next `ninja` builds everything again.

Nothing in Kiloflop starts a second `ninja` beside yours, so don't start one yourself in the same folder. If every build
says "premature end of file; recovering" and takes long, two of them have damaged the record: run `ninja -t recompact`
once.

## Adding to the build

A new part of Kiloflop needs to know three things:

- `Game.find()` in `game.py` gives the game's settings. `Game.modules` lists the modules with their dsd files. A step
  gets its game from `load_for_step`, and writes below `Game.build`: both depend on the version of the game.
- `linked_files(game.modules)` in `build/place.py` lists every part of every source: its module, its addresses and the
  object it becomes. `read_delinks` and `read_symbols` in `formats/dsd.py` read the files themselves.
- `write_graph` in `graph.py`, here in Kiloflop, is where steps are added. A game can't add its own. A step is a Python
  module with a `main()`, an `argparse` command line, and a `ninja.rule` and `ninja.edge` in the graph. The edge must
  name every file the step reads.

These outputs may be relied on:

| Path | What it is |
| --- | --- |
| `build/plan/<source>.json` | Where each part of a source goes |
| `build/obj/<source>.o` | The object as the compiler wrote it |
| `build/link/<source>.o` | The object as it is linked. objdiff has it in `build/objdiff/`, with the original's names in its references, and calls it "base" |
| `build/link/delinks/<source>.o` | The original of it, cut from the ROM, which objdiff calls "target" |
| `build/dsd.log` | All that dsd printed when it last crashed in a step of the build |
| `build/link/config/config.yaml` | dsd's config for this link. Give this one to dsd, not the game's own |
| `build/link/game.elf` | The linked game, with all symbols |
| `build/link/game.elf.xMAP` | The linker's map: what each object gave to the game, and what was left out. `.text.chicken` is the `.text` of `chicken.o` |
| `build/link/build/*.bin` | Each module |
| `build/progress/report.json` | objdiff's comparison of every function, after `ninja progress` |
| `build/compare.stamp` | Is newer than `game.elf` when every module matches |
| `build/shift/link/` | The same files as in `build/link/`, for the game that `kiloflop shift` moved |
| `build/shift/<game>-shifted.nds`, `<game>-original.nds` | That game, and the original to [compare it with](mods.md#when-the-game-moves) |
| `build/check/<name>.json` | The result of a check and all it found |

To stop with a message, raise `UserError(problem, fix)`: what is wrong and where, then what to do.
