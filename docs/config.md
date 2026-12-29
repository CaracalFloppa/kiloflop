# A game's settings

Two files at the top of the game's repository, both in [TOML](https://toml.io). `kiloflop.toml` is about the game.
`libraries.toml` is about the libraries it was linked with, and is optional. `requirements.txt` beside them says which
version of Kiloflop to use. Addresses are in dsd's own files, which Kiloflop reads but never writes, but for the names
that `kiloflop rename` changes. A setting that this page doesn't describe is an error.

## `kiloflop.toml`

```toml
[game]
name = "farm"                           # short, for file names: build/farm.nds
title = "The Farm Game"
rom = "roms/farm.nds"                   # where your own dump goes
rom_sha1 = "0123abcd..."                # which ROM it must be
dsd_config = "config/arm9/config.yaml"  # dsd's config of the main CPU
```

### Flags

`[flags]` gives names to lists of compiler flags. `"@name"` in any other list stands for the flags of that name.

```toml
[flags]
common = ["-O4,p", "-proc", "arm946e"]
game = ["-lang", "c++", "@common", "-i", "include"]
```

### How sources are compiled

A rule applies to the sources its `files` match, where `*` stands for any text, slashes included. Rules are tried in
this order, and a later one wins:

1. `[compile]`: every source
2. each `[[library.build]]` of `libraries.toml`, in order
3. each `[[exception]]`, in order
4. for a further [version](#versions) of the game, each `[[version.build]]` of its table

```toml
[compile]
compiler = "2.0/sp1p5"
flags = ["@game"]

[[exception]]
files = ["src/farm/weather.cpp"]
extra_flags = ["-O3"]
reason = "The original of this file is what -O3 gives."
```

| Setting | What it does |
| --- | --- |
| `files` | The sources the rule is for |
| `compiler` | The compiler's version, a folder of `toolchain/mwccarm/`. The assembler for `.s` files is in it too |
| `flags` | All of the flags: replaces those of earlier rules |
| `extra_flags` | More flags, after those of earlier rules |
| `drop_unused` | `true` leaves out new functions and data, those the game's `symbols.txt` does not name, when nothing uses them. It is `true` for libraries and `false` for other sources |
| `original` | The folder the library's sources came from: see `{original}` below |
| `reason` | Why, for the reader |

### The link

```toml
[link]
linker = "2.0/sp1p5"                    # a folder of toolchain/mwccarm/
flags = ["-proc", "arm946e", "-nostdlib", "-interworking", "-m", "Entry"]
irq_stack_size = 0x400                  # NitroSDK's settings for the size of its two stacks
system_stack_size = 0
```

`-m` names the function that the program starts with, by its name in `symbols.txt`. `dsd init` calls it `Entry`, and in
NitroSDK's source it is `_start`.

NitroSDK puts a few small sections right after its start-up code, whichever file and module they come from. List them in
their order in the game, starting with the start-up file itself:

```toml
[[link.startup]]
source = "src/lib/nitro/init/crt0.c"
section = ".rodata"
[[link.startup]]
source = "src/lib/wifi/socket.c"
section = ".version"
label = "socket_id_string"              # optional: a name for the place, for code in another module to use
```

### The ARM7 program

Optional. Without `[arm7]`, the ROM gets the original's.

```toml
[arm7]
layout = "config/arm7/layout.txt"       # what goes where: build/arm7.py describes this file
symbols = "config/arm7/symbols.txt"     # optional: its names and addresses, for `ninja check` and gaps
linker = "2.0/sp1p2"
link_flags = ["-proc", "arm7tdmi", "-m", "_start"]
irq_stack_size = 0x400
system_stack_size = 0x400

[[arm7.build]]                          # the same settings as an [[exception]]
files = ["vendor/nitro-sdk/*"]
compiler = "2.0/sp1p2"
flags = ["-O4,s", "-proc", "arm7tdmi"]
```

A part of the program that has no source yet can come from the ROM. Give its addresses in the layout, where the part is
among the sources, and name the functions that nothing else calls:

```
autoload WRAM 0x037f8000
  object vendor/nitro-sdk/libraries/spi/src/ARM7/spi.c
  gap 0x03804000 0x03804120 (.text)
keep sleep_now wake_up
```

Sources can use what `symbols` names inside a gap. `ninja progress` counts its bytes as missing. While the program has
gaps, a [mod](mods.md) can't change it: a gap is right only while everything stays at its address.

### What the checks need

Optional. [checks.md](checks.md) says what each check asks. In all patterns `*` stands for any text, slashes included.

```toml
[checks]
own_code = ["src/farm/*", "include/farm/*"]     # what the project wrote itself, sources and headers
names = "symbols/farm.yaml"                     # what is known about each function and variable
words = "config/words.toml"                     # words that must not come back
data_formats = "tools/farm_data"                # the Python package that reads the game's data files
count_only = ["gcc", "lint"]                    # checks that say how many problems there are, and never fail
```

| Setting | What it does |
| --- | --- |
| `own_code` | The code that `gcc`, `format`, `lint` and `source` look at, and whose text `addresses` reads. Without it, all of `src/` |
| `names` | A YAML file with two lists, `functions` and `data`. An entry has an `addr` and a `name`, and a `program` such as `ov002` when it is not in the main program. What only another [version](#versions) has also has a `version`. Anything else in it, such as a comment with the evidence, is for people. `kiloflop rename` keeps the old name as `aka`. It wants an entry to start with `  - addr: 0x02001234`, and the other lines of it to have four spaces in front |
| `words` | A TOML file: words, names and parts of names with their replacements, and where to look for them. `checks/names.py` describes its tables |
| `data_formats` | A package of the game's own: [data.md](data.md) has the smallest one |
| `count_only` | Checks to work towards, while there is much left to do. It can't have `modules`, `symbols`, `source` and `names`, which say whether the code is the game's |

A number that the [`addresses`](checks.md#addresses) check wrongly takes for an address, or an address that has to be a
number, has a table of its own. The check says when one is no longer needed.

```toml
[[checks.fixed_address]]
in = "hash_name"                        # the function, variable or file that the check names
address = 0x02123456
reason = "A constant of the hash, which happens to be in the range of addresses."
```

A check with nothing to go by is skipped: `format` without a `.clang-format`, `lint` without a `.clang-tidy`, `data`
without `data_formats`, `names` without `names` and `words`.

### Versions

A game that came out more than once, as a second revision or in another region, can have all of its versions built from
one source. `[game]` describes the first, and each further one has a table:

```toml
[flags]
revision = ["-DREVISION=0"]             # "@revision" is in the list `game`

[[version]]
name = "rev1"
title = "The Farm Game (revision 1)"
rom = "roms/farm-rev1.nds"
rom_sha1 = "0beec7b5..."
dsd_config = "config/rev1/arm9/config.yaml"
flags = { revision = ["-DREVISION=1"] }
compiler = "2.0/sp2"                    # its developers had a newer one by then

[[version.build]]                       # belongs to the [[version]] above it
files = ["src/lib/nns/*"]
compiler = "1.2/sp4"
reason = "This revision has a newer NitroSystem."
```

| Setting | What it does |
| --- | --- |
| `name` | What to type after `ninja`, and the version's folder in `build/`: small letters, digits, `_` and `.` |
| `title`, `rom`, `rom_sha1`, `dsd_config` | As in `[game]`. dsd's config is one of its own, and says where to unpack the ROM: give each version another folder |
| `flags` | Optional. Lists of `[flags]` that are others in this version. `[flags]` has to have the list, too |
| `compiler` | Optional. In the place of `[compile]`'s. The rules for libraries keep their own |
| `[[version.build]]` | Optional, as many as needed. How this version compiles some of the sources, with the settings of an `[[exception]]`. What it doesn't say stays as the earlier rules have it, `{original}` too |

All else is the same for every version. Where their code differs, the source says so: `#if REVISION >= 1`. A source that
only one version has is in the `delinks.txt` of that one.

| Command | What it does |
| --- | --- |
| `ninja rev1` | Builds this version and compares it with its ROM. A plain `ninja` builds the first version, and nothing of the others |
| `ninja rev1-check` | The checks whose answer depends on the version: `modules`, `symbols` and `addresses` |
| `ninja rev1-rom`, `ninja rev1-progress` | As `ninja rom` and `ninja progress`, in `build/rev1/` |
| `kiloflop diff --version rev1 FILE [FUNCTION]` | Compares with this version |
| `kiloflop shift --version rev1` | Moves this version's code and data |
| `kiloflop setup PATH` | Takes a dump of any version, and knows by its SHA-1 which one it is |

Nobody needs the ROM of every version. Without one, `ninja rev1` says that it is missing, and all else works.

The other checks, the GCC build, objdiff's window, clangd and `kiloflop mod` are about the first version. Only `source`
and `names` read the config of each: a function that the first version doesn't have needs an entry with
`version: rev1` in the file of names. `kiloflop rename` changes a name in all versions.

### The GCC build

```toml
[gcc]
fast_copy = false                       # true if you don't say
```

GCC copies a larger structure by calling `memcpy`, where the original compiler puts the instructions in place. That
compiler's library copies one byte at a time, which can cost a game milliseconds in every picture. So `ninja gcc` and
`kiloflop mod --gcc` link a faster one of Kiloflop's, `kiloflop/gcc/runtime_copy.s`. It copies whole words, only from
main memory to main memory, and calls the game's own `memcpy` for all else, such as hardware registers. A game whose own
is as fast can keep it with this setting. In a mod's `fast_memory` and `code_order`, `memcpy` means the faster one while
it is linked.

### Mods

```toml
[mods]
memory_to_spare = 200000                # bytes
```

How much of the memory that the game works with it can do without. [Mods](mods.md) that take more are an error. To find
out, play the parts of the game that use the most, look for the largest free block at the worst moment, and take off
what you want as a margin. Without this setting, `kiloflop mod` only says how much the mods take.

### Matching

`[[match.header_data]]` is about headers whose constants stand in every source: see [matching.md](matching.md).

## `requirements.txt`

One line names the version of Kiloflop the game uses, by the address and the SHA-256 of its package:

```
kiloflop @ https://github.com/CaracalFloppa/kiloflop/releases/download/v2.3.0/kiloflop-2.3.0-py3-none-any.whl#sha256=...
```

The page of each [release](https://github.com/CaracalFloppa/kiloflop/releases) has this line ready to copy. To take a
new version, change it. Every command stops with a message when another version is installed.

## `libraries.toml`

One `[[library]]` for each library, with where its source can be had, and below it how its files are compiled:

```toml
[[library]]
name = "nitro-system"
repository = "https://github.com/ntrtwl/NitroSystem"
commit = "d636fb5d2b212e8736f09859fff447be2bd0ac85"

[[library.build]]
files = ["src/lib/nns/*"]
original = "vendor/nitro-system/libraries/"
compiler = "2.0/sp1p5"
flags = ["@sdk", "-i", "{original}"]
```

`{original}` in a flag is the folder the file has in the library's own repository. Here `src/lib/nns/g2d/image.c`
gets `-i vendor/nitro-system/libraries/g2d`, and so finds the headers that are beside the original.

| Setting | What it does |
| --- | --- |
| `name` | The folder of the library in `vendor/` |
| `repository`, `commit` | The public source, and the exact version of it. A library without them has its source in the game's repository only |
| `folder` | The part of that repository that is the library |
| `sparse` | The files to fetch from it, when the rest is not needed, as [git's sparse patterns](https://git-scm.com/docs/git-sparse-checkout) |
| `generate` | A Python script of the library, with its arguments, that writes a header the library's sources need |
| `sources` | The recipes for the files that come from this library: see below |

`kiloflop setup` uses these. The build itself does not read them, only its `[[library.build]]` tables.

### Library files that are not in the repository

A game's repository can't always share a library's source, even when others have published it. It then has a *recipe*
for each such file, in the text file `sources` names, and `kiloflop setup` makes the file from the library in `vendor/`:

```
src/lib/nitro/os/os_irq.c
  from libraries/os/src/os_irq.c
  = 1-57
  + static u32 our_own_line;
  = 60-112
  = 58 indent 2 tabs
```

`=` takes lines from the library's file, by number, and `+` is a line of our own. A recipe with only the `from` line is
an exact copy. A file can also have lines of a second library: `with` names that one's file, and `&` takes its lines.
The start of `setup/sources.py` describes the rest.

Git doesn't show these files as new, because setup lists them in `.git/info/exclude`, the ignore file of your own clone.

Edit such a file as you would any other: setup leaves a file alone once you have changed it. To keep the change, record
it with `kiloflop library src/lib/nitro/os/os_irq.c`, which rewrites the recipe. If your editor saved the file with
Windows line ends, the command turns them into LF, because a recipe makes no others unless it is an exact copy.

For a new file, name the original too: `kiloflop library src/lib/nitro/os/os_tick.c
vendor/nitro-sdk/libraries/os/src/os_tick.c`. The second library's file, if there is one, comes last.

## dsd's files

[dsd's documentation](https://github.com/AetiasHax/ds-decomp/tree/main/docs) describes them. Kiloflop relies on this:

- `delinks.txt`: an entry marked `complete` is built from its source. Without that mark, its addresses are taken from
  the ROM, and the source is only compared: `kiloflop diff` and objdiff show how far it is. So give a function that
  doesn't match yet an entry of its own. The mark doesn't say that the source is finished: an assembly file can still
  take bytes from the unpacked ROM with `.incbin`, and `ninja progress` counts only what it has as functions.
- A source whose code is not in one piece has several entries, `chicken.cpp` with an address in each name:
  `src/farm/chicken@02081234.cpp`. The number is the entry's first address.
- `symbols.txt`: `local` marks a name that is private to its file, and `weak` one that several files define.
- Two things in one module can't share a name there. Write `name@file` for a copy of a function that several files
  define, and `file$name` for a private one, where `file` is the source's name without its folder and ending.