# A game's settings

Two files at the top of the game's repository, both in [TOML](https://toml.io). `kiloflop.toml` is about the game.
`libraries.toml` is about the libraries it was linked with, and is optional. Addresses are in dsd's own files, which
Kiloflop reads but never writes.

## `kiloflop.toml`

```toml
[game]
name = "farm"                           # short, for file names: build/farm.nds
title = "The Farm Game"
rom = "roms/farm.nds"                   # where your own dump goes
rom_sha1 = "5b30601c..."                # which ROM it must be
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
flags = ["-proc", "arm946e", "-nostdlib", "-interworking", "-m", "_start"]
irq_stack_size = 0x400                  # NitroSDK's settings for the size of its two stacks
system_stack_size = 0
```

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
linker = "2.0/sp1p2"
link_flags = ["-proc", "arm7tdmi", "-m", "_start"]
irq_stack_size = 0x400
system_stack_size = 0x400

[[arm7.build]]                          # the same settings as an [[exception]]
files = ["vendor/nitro-sdk/*"]
compiler = "2.0/sp1p2"
flags = ["-O4,s", "-proc", "arm7tdmi"]
```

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
| `sparse` | The folders to fetch from it, when the rest is not needed |

The build itself does not read these four.

## dsd's files

[dsd's documentation](https://github.com/AetiasHax/ds-decomp/tree/main/docs) describes them. Kiloflop relies on this:

- `delinks.txt`: a source marked `complete` is compiled. Without that mark, its addresses are taken from the ROM.
- A source whose code is not in one piece has several entries, `chicken.cpp` with an address in each name:
  `src/farm/chicken@02081234.cpp`. The number is the entry's first address.
- `symbols.txt`: `local` marks a name that is private to its file, and `weak` one that several files define.
- Two things in one module can't share a name there. Write `name@file` for a copy of a function that several files
  define, and `file$name` for a private one, where `file` is the source's name without its folder and ending.
