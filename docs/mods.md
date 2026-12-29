# Mods

A mod is your own code in the finished game. It lives in a folder of its own, and says which functions of the game it
replaces. `kiloflop mod` compiles it, links it into the game and writes a ROM. The game's folder is only read, but
`ninja` has to have built it.

```sh
cd farm-decomp
kiloflop mod ../loud-hens --out build/mod               # writes build/mod/farm-loud-hens.nds
kiloflop mod ../loud-hens ../long-days --out build/mod  # both in one ROM
```

[design.md](design.md) says why mods are built this way.

## The folder

```
loud-hens/
    mod.json
    code/src/arm9/hens.cpp      a source for the main program
    code/src/ov002/coop.cpp     one for the overlay ov002
    code/include/               headers of your own
    code/patches/               changes to the game's own files: see below
```

The folder that a source is in says where its code goes. `arm9` is the main program, which is always there. Code in an
overlay's folder is there while the game has that overlay loaded, and takes no memory at other times. `itcm` is the fast
memory: 32 KB, most of which the game may have filled. `arm7` is the program of the second CPU, and its sources are C.
A source anywhere else in `code/src/`, also in a folder inside one of these, is an error, unless `leave_out` names it.

`#include` finds the game's headers, your own, and `mod.h`, which has the three macros below. Sources are compiled with
the compiler and flags of the game's own code.

## Replace a function

```cpp
#include "farm/Chicken.hpp"
#include "mod.h"

MOD_REPLACES(_ZN7Chicken3layEi);
void Chicken::lay(int eggs)
{
    lay_native(eggs * 2);
}
```

The name in `MOD_REPLACES` is the one in the game's `symbols.txt`. Every caller now gets your function. `lay_native` is
the game's own, and you don't have to declare it. For a plain function `feed` it is `feed_native`.

## Replace the functions of one class

```cpp
class LoudChicken : public Chicken {
public:
    virtual void update();
    ~LoudChicken();
};
MOD_SUBCLASS(LoudChicken, Chicken);

void LoudChicken::update()
{
    Chicken::update();
    cluck();
}
```

Every `Chicken` that the game makes is now a `LoudChicken`. Use this when the game inherits `update` from a class that
other animals share. The game has already decided how much memory a chicken gets, so your class can't add variables, and
it can't add virtual functions. Declare the destructor last and without a body.

## Use something `static`

```cpp
MOD_SHARES(s_egg_count);
extern int s_egg_count;

MOD_SHARES(Barn.cpp, s_doors);          // when several files have an s_doors
namespace Barn_cpp { extern int s_doors[4]; }
```

## `mod.json`

```json
{
  "id": "loud-hens",
  "decomp": "4f1c2ab",
  "fast_memory": "code/fast.txt",
  "code_order": "code/order.txt",
  "switches": {
    "debug": {"sources": ["*/debug*"]},
    "feathers": {"sources": ["arm9/feathers.cpp"], "needs": ["debug"], "macro": "FEATHERS"}
  },
  "build_switches": ["debug"]
}
```

| Setting | What it does |
| --- | --- |
| `id` | The mod's short name. The only setting that has to be there |
| `decomp` | The commit of the game's source that the mod was written for. Errors about names mention it |
| `src`, `include` | Where the sources and headers are, if not in `code/src` and `code/include`. `src` can be `.`, the mod's folder itself. What is outside the folders of modules is then not looked at |
| `extra_flags` | Compiler flags on top of the game's |
| `fast_memory` | A file with a function's name on each line, of the game or the mod. They go into the fast memory in this order, while they fit |
| `code_order` | A file with a function's name on each line, of the game or the mod. With `--gcc` they lie in the main program in this order: see [below](#the-order-of-the-code) |
| `switches` | Parts of the mod that can be off. `sources` are theirs alone, `needs` names switches that come on with them, `macro` is defined while they are on (`MOD_DEBUG` if you don't say), `fast_memory` is one more list, and `code_order` is a list that takes the place of the mod's own |
| `build_switches` | The switches that are on without asking. A name that `switches` doesn't have only defines its macro |
| `leave_out` | Sources that never take part, or with `"with": "debug"`, not while that switch is on: `[{"sources": ["arm9/old*"], "reason": "..."}]` |
| `overlays_after` | The game's overlay that the mod's own overlays lie behind |
| `fixed_addresses` | Numbers that only look like an address, or have to be that one: see [below](#when-the-game-moves) |
| `arm7_block` | The block of the second CPU's memory that its sources go to. `WRAM` if you don't say |

Other programs may keep their own settings here. Kiloflop leaves alone what it doesn't know.

`--with feathers` and `--without debug` turn switches on and off for one build. `--only hens,coop` builds just the
sources of these names, and turns every switch off that `--with` doesn't name.

### Code for one compiler

`--gcc` turns on a switch that every mod has, `gcc`, and defines `MOD_GCC`. It can't be turned on or off in another
way. `mod.json` can give it sources, which take part only with `--gcc`, and lists. `leave_out` names those that take
part only without, and a switch that `needs` it is an error in other builds:

```json
"switches": {
  "gcc": {"sources": ["*/gcc_*"], "code_order": "code/gcc-order.txt"},
  "smooth": {"needs": ["gcc"]}
},
"leave_out": [{"sources": ["*/original_*"], "with": "gcc", "reason": "GCC doesn't need this"}]
```

`MOD_GCC` says that GCC compiles the game too. With `--hybrid` it compiles only the mods, and only `__GNUC__` is
defined.

## Several mods

Give their folders in the order you want them loaded. A mod can include the headers of the others. These are errors, and
each names the mods, the files and the function:

- two mods replace the same function, or define a function or class of the same name
- two mods have a class that takes the place of the same class of the game

`_native` is always the game's version, never another mod's. `operator new` becomes `operator_new_native`. You can
replace a constructor or a template, too, but C++ has no way to write a call to the game's version of those. With
`--gcc`, a constructor or destructor has two names, `C1` and `C2`: replace both. Without, the one that the game doesn't
have is left out.

`code/patches/` holds changes to the game's own files, for what the macros can't do, such as one line in the middle of a
large function. Kiloflop doesn't apply them, because two mods may change the same lines, and someone has to decide.
Apply them to a copy of the game's folder, run `ninja` there, and then `kiloflop mod` with `--patches-applied`.

## The memory it takes

What a mod adds is gone from the memory that the game works with while it runs. `kiloflop mod` says how much that is.
If the game's settings say how much it can spare, more than that is an error: see [config.md](config.md#mods).

The game's code moves when something is added in front of it. On a console that alone can make a game slower, when two
parts of it that run in turn come to share a place in the CPU's cache. So each part of the ROM that grows does so by a
multiple of 2 KB, which leaves such places as they were.

## When the game moves

A mod makes functions longer and adds new ones, so the game's own code and data end up at other addresses. That is safe
as long as the game never counts on an old one. In a game that passes `ninja check`, this is what you can rely on:

- The [`addresses`](checks.md#addresses) check finds no address that is written as a number: in the project's own code,
  in the libraries and in what has no source yet. That page also says what the check can't see.
- So code, data and variables may grow in the main program, in the fast memories and in every overlay, while the memory
  lasts.

Your mod has to do its part. Use the names of the game's variables, with `MOD_SHARES` where one is `static`, and never
an address that you saw in an emulator. `kiloflop mod` stops when it finds one, by the same rules as the check: in the
mod's sources and headers, but for those in `arm7/`, and in what was compiled from them. For a number that is no
address, `mod.json` has an exception:

```json
"fixed_addresses": [{"in": "code/src/arm9/hens.cpp", "address": "0x02123456", "reason": "A color"}]
```

`in` is the file, function or variable that the message names. Cheat codes for the original game write to fixed
addresses, and stop working. Only [`--hybrid`](#--hybrid) keeps those, so a mod may have addresses there.

Whoever works on the decompilation can put it to the test:

```
kiloflop shift
```

This builds the game once more with everything elsewhere: all functions, data and variables of the main program, the
fast memories and every overlay. The data moves by different distances, so variables that are far from each other don't
keep theirs. Only the first bytes of the program stay, up to the end of its start-up code, because the ROM's header says
where the program starts. The game's folder needs nothing for this but a finished `ninja`, and there is nothing to set
up.

```
main    9,906 functions and variables moved, by 256 to 3,392 bytes, 15 stay in their place
itcm       24 functions and variables moved, by 256 to 256 bytes
ov002   3,043 functions and variables moved, by 3,424 to 4,064 bytes
...
The game has 4,736 bytes less memory to work with, of 214,712 that it can spare
build/shift/farm-shifted.nds
build/shift/farm-original.nds, to compare it with
```

It checks that nothing lies in the place of something else, and lists the addresses that the check finds, which are now
wrong. If there is one, it ends with an error, after it has written the ROM. It also shows less likely ones, such as a
number in the game's data that is where something starts, but that `relocs.txt` doesn't have. Those are no error: most
are colors or small numbers side by side. Look at each once.

What no program can see in the code can show when you play. Playing alone isn't enough either: a wrong address goes
unnoticed while its old place happens to hold the right number, such as 0. Kiloflop has no emulator, so this part is
yours: play both ROMs in one emulator, from the same save and at the same time of its clock, with the same buttons in
the same frames, and compare the pictures. Most emulators can record the buttons as a movie and play it for the other
ROM. Go through parts of the game that load different overlays. Both have to show the same in every frame. The first
picture that differs is close to the mistake.

Take `farm-original.nds` for this, and not your dump. The shifted game's program and overlays are a little longer, so
they take a little longer to load, and a picture can come a frame later. The game's animations and random numbers then
go another way, although nothing is wrong. This copy of the original has zeros behind them, where the memory is empty
anyway, so that loading takes as long in both. If the emulator has a setting for exact timing of the CPU's cache, turn
it off. A few differences are left that are no wrong address: the same pictures a frame early or late for a while, or
one frame in which only two or three lines differ, because the game blanked the screen while it was being drawn. A wrong
address shows in something that stays wrong, or in a crash.

## `--hybrid`

This keeps every address of the original game. The mods' code is in a block behind the game, and it is compiled with
GCC, which has to be installed: see [checks.md](checks.md#the-gcc-build). Cheat codes for the original game keep working
where the mods didn't replace anything. Code for overlays is in that block too, so it takes its memory all the time.
Lists for the fast memory have no effect, and changes to the game's own files are an error. A source with functions in
the original compiler's assembly, `asm void wait() { ... }`, still goes to that compiler.

## `--gcc`

This compiles the game's own code with GCC as well, as `ninja gcc` does. Every address of the game changes. In return
you choose how it is compiled:

```sh
kiloflop mod ../loud-hens --out build/mod --gcc --gcc-flags="-mthumb -Os" --gcc-fast-flags=-O3
```

`--gcc-flags` are for the game's code: these make it as small as possible, which leaves the game more memory.
`--gcc-fast-flags` are for the sources that have code in the fast memory. Without any, GCC optimizes for speed.

GCC may work out at build time what a `static const` table says, and then not keep the table. A mod can read such a
table with `MOD_SHARES`, or get the error that it isn't there, but it should not write to one in any kind of build.
Replace the function that uses it.

Calls of `memcpy` go to a faster one of Kiloflop's, unless the [game's settings](config.md#the-gcc-build) say
otherwise. If a mod replaces `memcpy`, all calls go to the mod's.

### The order of the code

The CPU keeps the last 8 KB of code that it used in its cache. Functions that run in turn can push each other out of it,
and which ones do depends on their addresses. With `--gcc` the game's functions have other sizes, so any change to the
code can make something else slower, where nobody would look for it. The functions of `code_order` always lie one after
another, in the list's order, so what they do to each other stays the same from build to build.

The list has the names that the linker sees, such as `_ZN7Chicken4walkEv`. It can have functions that a build doesn't
have, for example of a switch that is off. They are left out, and so is what lies in the fast memory. `kiloflop mod`
says how many it found. The functions that run most belong in the list. A good order for them comes from measuring:
record in an emulator which code the CPU fetches, and try orders against a model of the cache.

Builds with different code need different orders: one that is good for the first can be worse than none for the second.
So a switch can have a `code_order` of its own, which counts while the switch is on, and the mod's own list doesn't. If
several such switches are on, the last one in `mod.json` counts.

## Overlays of your own

If the game's overlays are ov000 to ov009, then the folder `ov010` is a new one. It lies behind an overlay of the game
that `overlays_after` in `mod.json` names, up to where the longest of the game's overlays ends. That memory is free
whenever the game has only shorter ones loaded, so code there takes nothing from the game.

The game doesn't know your overlay, so your code has to load it, for example whenever the game loads the one before it:

```cpp
MOD_REPLACES(FS_LoadOverlay);
extern "C" BOOL FS_LoadOverlay(MIProcessor target, FSOverlayID id)
{
    BOOL loaded = FS_LoadOverlay_native(target, id);
    if (id == 9) {
        FS_LoadOverlay_native(target, MOD_OVERLAY_FIRST);
    }
    return loaded;
}
```

Every source of a mod, but for those in `arm7/`, has `MOD_OVERLAY_FIRST`, the number of the first new overlay, and
`MOD_OVERLAY_COUNT`. Variables with constructors work there: they are made when the overlay is loaded.