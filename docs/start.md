# Start a new game

From your dump of a game that nobody has begun to a repository that builds it, and to the first function with a source.
The build matches from its first minute: what has no source yet is cut from your ROM. After that, every function you
write takes the place of a piece of the ROM.

You need what the [README](../README.md#build-a-game) lists. The commands are for Linux. On Windows, write
`toolchain\dsd` for `toolchain/dsd`, and `rmdir /s extract` for `rm -r extract`.

## 1. The repository

Make a folder with `git init`, and four files in it.

**`requirements.txt`**: the line that Kiloflop's [release page](https://github.com/CaracalFloppa/kiloflop/releases) has
ready to copy.

**`.gitignore`**: the ROM, what is cut from it and what belongs to others must never get into git.

```
/roms/
/extract/
/toolchain/
/vendor/
/build/
/build.ninja
/objdiff.json
/compile_commands.json
/.cache/
/.venv/
```

**`kiloflop.toml`**: this is a whole one. Write your game's name and title in it, and the SHA-1 of your dump, which
`sha1sum dump.nds` prints (on Windows, `certutil -hashfile dump.nds SHA1`). The rest can stay as it is for now.

```toml
[game]
name = "farm"                           # short, for file names
title = "The Farm Game"
rom = "roms/farm.nds"                   # setup copies your dump to this place
rom_sha1 = "0123456789abcdef0123456789abcdef01234567"
dsd_config = "config/arm9/config.yaml"

[compile]
compiler = "2.0/sp1p5"
flags = ["-O4,p", "-proc", "arm946e", "-interworking", "-enum", "int", "-char", "signed", "-lang", "c++",
         "-Cpp_exceptions", "off", "-RTTI", "off", "-i", "include"]

[link]
linker = "2.0/sp1p5"
flags = ["-proc", "arm946e", "-nostdlib", "-interworking", "-m", "Entry"]
irq_stack_size = 0x400
system_stack_size = 0
```

**`README.md`**: at least which game it is, which release of it, and the four commands of
[Build a game](../README.md#build-a-game).

## 2. The programs

```
python3 -m venv .venv && . .venv/bin/activate       # Windows: python -m venv .venv, then .venv\Scripts\activate
pip install -r requirements.txt
kiloflop setup path/to/your/dump.nds
```

This gets the compilers and the other programs. Then it stops and says that dsd has not described the game yet.

## 3. The addresses

[dsd](https://github.com/AetiasHax/ds-decomp) finds the functions, the data and what refers to what, and writes it to
`config/`. From then on those files are yours, and Kiloflop goes by them.

```
toolchain/dsd rom extract --rom roms/farm.nds --output-path extract
toolchain/dsd init --rom-config extract/config.yaml --output-path config --build-path build
rm -r extract
kiloflop setup
```

dsd needs the unpacked ROM once before `kiloflop setup` can make its own, which is what the last two lines are for.
dsd's warnings about calls into the middle of a function are normal.

## 4. The first build

```
ninja
ninja rom
```

The first says nothing at the end, and that means that every module matches. The second says that `build/farm.nds` is
the original game, byte for byte. Commit what `git status` shows: it should be your four files and `config/`.

## 5. The first function

Choose a short one that calls nothing. `config/arm9/symbols.txt` lists all functions of the main program, each with its
address and size:

```
func_02041234 kind:function(arm,size=0x1c) addr:0x02041234
```

Say in `config/arm9/delinks.txt` which source it is going to be in, with an empty line before the entry. `end` is the
address plus the size:

```
src/price.cpp:
    .text       start:0x02041234 end:0x02041250
```

(For a function of an overlay, both files are in the overlay's own folder, `config/arm9/overlays/ov002/`.) Then write a
first version of `src/price.cpp`, with nothing in the function:

```cpp
extern "C" int func_02041234(int first, int second)
{
    return 0;
}
```

`extern "C"` is there because the compiler writes the types of the parameters into a C++ function's name, and
`symbols.txt` has only `func_02041234`. Now look at what the ROM has:

```
kiloflop diff src/price.cpp func_02041234
```

The left column is the function as it is in the game, and the right one is yours. Change the source until it says that
the function matches. Reading the instructions is the craft of it, and [decomp.me](https://decomp.me) has many people
who like to help. [objdiff](https://github.com/encounter/objdiff) shows the same in a window, each time you save the
file.

The entry has no `complete` yet, so the game still has the ROM's copy, and `ninja` works whatever state the source is
in. When the function matches, add that line. From then on the game is built from your source:

```
src/price.cpp:
    complete
    .text       start:0x02041234 end:0x02041250
```

Run `ninja`. If it says nothing, the game matches with your function in it.

## 6. The compiler

The ROM doesn't say which version of the compiler made it, nor with which flags. The ones above are a guess that is
often close. Find out early, with a few functions of different kinds, some of them long:

- `ls toolchain/mwccarm toolchain/mwccarm/*` shows the versions, from the oldest, `1.2`, by way of `2.0` to `dsi`.
- Write functions whose meaning you are sure of. If the same small thing stays different in all of them, such as the
  order of two instructions or how a function saves its registers, try another `compiler`.
- `-O4,p` optimizes for speed and `-O4,s` for size. `-enum min` and `-char unsigned` are what the compiler does without
  a flag, and the other choice is in the file above. They show in how many bytes are read and whether they are signed.
- Nintendo's libraries were compiled apart from the game, maybe by another version. Give them rules of their own when
  you get to them: [config.md](config.md#how-sources-are-compiled).

## 7. From here on

- **Names.** When you know what a function does, `kiloflop rename func_02041234 price`. To make it a C++ function,
  take `extern "C"` away and run `kiloflop diff src/price.cpp`: it says which name the compiler has now, such as
  `_Z5priceib`. Write that in `symbols.txt` in place of the old one.
- **Checks.** `ninja check` says of most checks that they were skipped, because they have nothing to go by yet. A
  `.clang-format` and a `.clang-tidy` turn on two of them. [config.md](config.md#what-the-checks-need) has the rest.
- **Libraries.** A good part of every game is Nintendo's NitroSDK and other libraries, and some of their source is
  public. `libraries.toml` says where: [config.md](config.md#librariestoml).
- **Progress.** `ninja progress` counts what matches.
- **How it works.** [build.md](build.md) follows one function from its source to the ROM.
