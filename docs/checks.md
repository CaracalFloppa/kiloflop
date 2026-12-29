# The checks

`ninja check` answers eleven questions about a game and prints one table:

```
modules    passed   12 modules and the ARM7 program match, and so does the ROM
symbols    passed   15000 names, and every reference
addresses  passed   700 objects, and no address is a number
gcc        passed   250 sources compile with GCC 16.2.0 and link
format     passed   600 files
lint       failed   250 sources, 1 problem
source     passed   600 sources and headers
names      passed   9000 names are the same in names.yaml, no replaced word in 1200 files
libraries  passed   300 files from 5 libraries
data       skipped  the game has no formats for its data
docs       passed   800 links, 1300 files

lint failed. When it passes: clang-tidy has nothing to say about the game's own code.
src/farm/chicken.cpp:41: variable name 'n' is too short, expected at least 3 characters [readability-identifier-length]

Skipped, so nobody looked: data (the game has no formats for its data).
```

Run it before you share a change, in a git clone: the checks ask git which files are the project's. The first run takes
minutes. After that a check runs only when a file it reads has changed, or when it could not finish, so there is no
smaller set of checks to choose for daily use. With nothing changed, ninja only prints the table again. Each check tells
ninja which files it read, in `build/check/<name>.d`.

| Result | What it means |
| --- | --- |
| passed | It looked and found nothing |
| failed | It found the problems below the table. The first 20 are shown, and `build/check/<name>.json` has all |
| counted | It found problems, but the game's config has it under `count_only`, so it doesn't fail. `build/check/<name>.json` has them |
| skipped | It can't be answered here, or it found nothing to look at. The last line of the output repeats what was skipped and why. The other checks still count |
| broken | The check itself stopped with an error, which is a fault in Kiloflop. It counts as failed, and runs again every time |

A source that doesn't compile stops ninja before the table, with the compiler's message.

In a game with [several versions](config.md#versions), `ninja check` is about the first one, and says so in its last
line. `ninja VERSION-check` runs `modules`, `symbols` and `addresses` for another.

## What each one asks

| Check | When it passes | What to do when it fails |
| --- | --- | --- |
| `modules` | Every ARM9 module, the ARM7 program and the packed ROM are the original's, byte for byte | It names the functions that differ. `kiloflop diff FILE FUNCTION` shows one |
| `symbols` | Every name in `symbols.txt` is at its address in the linked game, and every reference in `relocs.txt` leads where the ROM's does | Correct the name or address it lists |
| `addresses` | No address of code or data is written as a number, so that a mod may move everything | Use the name of what is there. See [below](#addresses) |
| `gcc` | The game's own code compiles with GCC, and links | See [the GCC build](#the-gcc-build) |
| `format` | clang-format would change nothing. `.clang-format` in the game's repository has the style | `kiloflop fix FILE`, or `kiloflop fix` for all of them |
| `lint` | clang-tidy finds nothing. `.clang-tidy` lists what it looks for, such as names that are too short | Correct the code |
| `source` | No assembly, in a `.s` file or in C++, no field read by its offset, no call through a cast, no statement that does nothing, no comment with `FAKEMATCH`, by which people mark code that only matches by a trick, and no source that isn't in the game | Write what the developers would have written |
| `names` | `symbols.txt` and the project's file of names (the path in `[checks]`, with the evidence for each name) agree, every name of a function in the project's own code is there, and no replaced word is back | Correct the one that is wrong, or write the word it asks for |
| `libraries` | `vendor/` holds the versions that `libraries.toml` asks for, and each library file is what its recipe makes | `kiloflop library FILE` records a change, and `kiloflop setup` undoes one |
| `data` | Every data file of the game that is decoded builds back to the same bytes | Correct the format, in the game's own tools |
| `docs` | Links between documents lead to a file that exists (nobody looks for the `#section`), and no file has the marks of an unfinished merge | Correct the link, or finish the merge |

`gcc`, `format`, `lint` and `source` are about the project's own code, which `own_code` in the game's config names. The
others look at every file, or at the built game. [config.md](config.md#what-the-checks-need) has the settings.

## Addresses

A game that matches can still count on the places that its code and data have. `*(int *)0x02123456 = 1` works until
somebody makes a function longer. Then the variable is somewhere else, and nothing says so. `addresses` fails when it
finds such a number, like `modules` does for a wrong byte. It looks at the text of the project's own code, and at every
object that is linked, which includes the libraries and what is still cut from the ROM.

Few numbers that look like an address are one. The check takes a number for an address when the linker has no part in
it, and

- it is written with all its digits in the project's own code, or
- it is among the numbers that a function reads, and it is where a function starts, in a variable, or the end of a
  module, or
- it is in data, and `relocs.txt` says that the ROM has an address there. If the data is new, being where a function or
  variable starts is enough.

It also finds a jump that the linker doesn't know of, and the use of an overlay's name in another overlay that takes its
place in memory.

These it doesn't see:

- An address that a function puts together itself: a start and a distance, two halves, or one round number such as
  `0x02100000`, which fits into an instruction. It is found if the text has all its digits.
- An address in data that doesn't lie on a multiple of four bytes, as in a packed structure.
- A number in the game's own data that `relocs.txt` should have and doesn't, a number that leads inside a function, and
  one in new data that leads inside something. Most of these are no addresses. `kiloflop shift` lists the likely ones.
- Code that is right only because two things lie next to each other, or a certain distance apart.
- The second CPU's program.

Some addresses are right as numbers, and the check knows them: the hardware's registers, the memory that both CPUs
share, the second CPU's own, and the starts of the main memory and of the fast memories. For another number that isn't
an address, or has to be one, the config has an exception: [config.md](config.md#what-the-checks-need).

[`kiloflop shift`](mods.md#when-the-game-moves) asks the same, and then does move everything.

## Exceptions

An exception to a check stands in the code it is about, at the end of the line or in the comment above it, with its
reason. `addresses` has its exceptions in `kiloflop.toml`, because it looks at compiled code, where no comment is. The
`names` check has lists for words: `skip` and `kept_names` under `[look]` in the file that `words` in `kiloflop.toml`
names. (The `[[exception]]` in `kiloflop.toml` is something else: other compiler flags for a source.) An assembly file
has its exception in the first line. Only a source that isn't in the game can't be excepted: give it an entry in
`delinks.txt`, or delete it.

| Check | How to write it |
| --- | --- |
| `source` | `// source-ok: the original is assembly, too` |
| `names` | `// word-ok: the title of an event in the game` |
| `lint` | `// NOLINT(readability-identifier-length): the letters of the formula above` |

## Without a ROM

`kiloflop setup --without-rom` gets the compilers and the libraries. `ninja check` then runs what needs no ROM and skips
`modules`, `symbols` and `data`. `gcc` compiles but doesn't link, because a part of what it links is cut from the ROM,
and `addresses` only reads the project's own code. This is what a server can run that must not have the ROM.

## The GCC build

`ninja gcc` makes `build/<game>-gcc.nds`: the game's own code compiled by a GCC of today, with the libraries as the
original compiler made them. It doesn't match and isn't meant to. It shows that the source is real C++, and an emulator
or a console can run it. `ninja check` only compiles and links it. It needs `arm-none-eabi-g++` 15 or later, from your
system's package manager or from [Arm](https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads).
`kiloflop/gcc/__init__.py` lists its steps. Variables with constructors are made in the original's order, because one
can need another: this step stops if the linked program has another one.

Everything else that the checks use comes with Kiloflop in a fixed version, so the answers are the same on every
computer. GCC is the exception, and the table shows its version.

## Adding a check

`CHECKS` in `kiloflop/checks/__init__.py` is the table. Write `kiloflop/checks/<name>.py` with a function
`check(tree)` that returns a `Report`, and add its row. Read files through `tree` only: it is how ninja learns when to
run the check again.
