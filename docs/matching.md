# Matching a function

Matching is writing C++ that the game's compiler turns into the ROM's own instructions. `kiloflop match` helps with one
function at a time, from "what is this?" to "the game is built from my source". It works on any game that Kiloflop
builds. The rest of Kiloflop doesn't need it.

It needs one more package, which decodes instructions: `pip install capstone==5.0.9`. When everybody who works on the
game should have it, write `kiloflop[match]` in place of `kiloflop` in the game's `requirements.txt`.

| Command | What it prints or does |
| --- | --- |
| `kiloflop match list [SOURCE]` | What has no source yet, the easy ones first, and what each still needs. With a source: only what lies around its functions in the ROM |
| `kiloflop match show FUNCTION` | The ROM's instructions, short enough to read, with who calls the function |
| `kiloflop match near FUNCTION` | Functions with the same code, and what differs between the two. Then those that share a part of it |
| `kiloflop match data FUNCTION [LAST]` | The tables and texts it reads, as C++, and their lines for `delinks.txt` |
| `kiloflop match switch FUNCTION` | The whole source of a function that only turns numbers into another |
| `kiloflop match compare SOURCE FUNCTION` | Your function beside the ROM's, and of what kind the differences are |
| `kiloflop match try SOURCE FUNCTION [FILE]` | Compiles many forms of a function and lists the nearest |
| `kiloflop match claim SOURCE FUNCTION...` | Writes into the game's config that the source has the function |

A function is given by its name, a part of that, or its address. `ov002:0x02123456` is the one in that overlay.
`Chicken::lay=0x02123456` says what your source calls a function that has no name in `symbols.txt` yet. `--version`
works on another [version](config.md#versions) of the game.

Only `claim` changes the game's config, and only `try --keep` changes a source.

## From the ROM to a match

**Choose one.** `kiloflop match list` puts functions first that need the least. One whose twin has a source is nearly
written. Then come those with nothing in the way, and the others say what they wait for.

**Look for a model.** `kiloflop match near 0x02123456` finds the twin:

```
func_ov002_02123456, 96 bytes, in no source

The same code, but for what it calls and reads:
  Cow::moo   0x02124262, src/farm/cow.cpp

  here               in Cow::moo
  chicken_sounds     cow_sounds
  "The hen clucks"   "The cow moos"
```

Copy `Cow::moo`, put the left side in place of the right, and it matches. Without a twin, a function that shares half of
the code shows you which classes and helpers to expect.

**Read it.** `kiloflop match show` for the instructions. If the function is one big `switch` that returns numbers,
`kiloflop match switch` writes all of it. For a first draft of any other, use the decompiler
[m2c](https://github.com/matt-kempster/m2c), which [decomp.me](https://decomp.me) runs for you. objdiff's decomp.me
button sends the function there, but only one that an entry in [`delinks.txt`](config.md) gives to a source. The entry
doesn't need `complete`.

**Give it its data.** `kiloflop match data` prints the tables and texts. They have to stand in your source in the ROM's
order. Read what it lists under "Not sure". A table in another module, such as the main program's when the function is
in an overlay, belongs to a source there. Only declare it.

**Write it, and compare.** The config doesn't have to know about the function yet:

```sh
kiloflop match compare src/farm/chicken.cpp Chicken::lay=0x02123456
```

The last lines say what kind of differences are left. Work on them in this order, because each can cause those below it:

| Kind | What it is | What usually decides it |
| --- | --- | --- |
| instructions | Another one, or one more or less | The type of a variable, an inline function, or the form of a loop or a condition |
| order | The same ones, earlier or later | The order of two statements, and what a function that you call is declared to return |
| names | Another function or table | The source, or a wrong name in `symbols.txt` |
| numbers | Another constant or offset | A member that is missing in a class, or has another size |
| stack | Another place on the stack | The order in which the locals are declared |
| registers | The right code in other registers | Where and in which order the locals are declared |

**Let it try.** When you don't know which of several forms is right, write all of them. In a file of its own:

```cpp
void Chicken::lay(@{int@|s16@|u32@} count)
{
    @{nest->eggs += count;@|nest->eggs = nest->eggs + count;@}
    @{if (count == 0) { return; } cluck();@|if (count != 0) { cluck(); }@}
}
```

`kiloflop match try src/farm/chicken.cpp Chicken::lay lay.cpp` compiles the twelve forms and lists the nearest. When
only registers differ, `--locals` alone is often enough. It moves the locals' declarations and keeps the statements as
they are, so the function always does the same. With more forms than `--most`, the search goes on from the best ones.
The nearest form is in `build/match/`, and with `--keep` one that matches goes right into the source. Ctrl-C ends the
search. It still lists what it has found, but the command counts as failed.

A form that matches can still be one that nobody would write. If it looks odd, look for the natural one that it stands
for: often an inline function, an enum or a member of another class.

**Claim it.** `kiloflop match claim src/farm/chicken.cpp Chicken::lay=0x02123456` compares once more and writes
`delinks.txt`, `symbols.txt` and `relocs.txt`, also for the tables and texts. Then it compares the whole source, and if
that doesn't match, the config is as it was. From then on `ninja` builds the game from your function. You can claim one
that doesn't match, too: the build keeps the ROM's copy, and objdiff shows yours beside it.

Only functions get their names from your source. A table that other sources can use has to have the name that is in
`symbols.txt`. `kiloflop rename data_0218f000 egg_prices` changes it there.

Several functions can go in one command, and sometimes they have to: the compiler can write all constants of a source as
one piece, and then the functions that read them match together or not at all.

## Beside the tools you may know

| If you know | Here |
| --- | --- |
| [asm-differ](https://github.com/simonlindholm/asm-differ) | `compare` says of what kind the differences are, but has no colors and doesn't wait for you to save. objdiff's window has both, for a source with an entry in `delinks.txt` |
| [decomp-permuter](https://github.com/simonlindholm/decomp-permuter) | `try` compiles the forms that you wrote, and moves locals. It makes no random changes of its own, so it finds nothing that you didn't think of. Nothing here runs the permuter for you |
| [m2c](https://github.com/matt-kempster/m2c) | There is no decompiler here, except for a `switch`. What `show` prints is for people, and m2c can't read it |
| [decomp.me](https://decomp.me) | It is the place to ask others for help. What you find there you copy into the source yourself |

## What decides the code

These rules are for the compilers of CodeWarrior for DS, 1.2 to 2.0. They are what the last few percent hang on.

**Registers.** The compiler gives them out in the order of the declarations, not of the statements.

- Declaring one local at the top of the function, without its value, can put every register in its place.
- A value from an inline function comes after the function's own locals. Try a local for it, or take one away.
- An index or parameter that is an `enum` gives other registers and other address arithmetic than an `int`. So does an
  unsigned one.
- `a = b = c = 0;` keeps the zero in a register, and three statements load it again. `list[i] = x++;` isn't the same as
  `list[i] = x; x++;`.
- One pointer that is used in two loops isn't the same as one for each.

**Order.** The compiler sorts instructions within a window that ends with a certain number of them.

- In a long run of calls that is right but for a few places, look at what the called functions are declared to return. A
  result that nobody uses still counts, so `void` in place of `int` can put a whole page right.
- `s16 y; s16 x = a; y = b;`: where a value is worked out follows the statement, and its register the declaration.

**Instructions.**

- `lsl` and `asr` by 16 or 24 is a cast to a smaller type, often that of a parameter or of a returned value.
- `moveq r0, #1; movne r0, #0; cmp r0, #0` in front of a branch is an inline function that returns `bool`.
- A branch from inside a loop to a place behind the next one is a `return` in an inline function.
- `cond ? a : b` saves the `mov` that `if` and `else` leave behind.
- The cases of a `switch` stand in the ROM as in the source. An address that isn't folded into the offset of a load
  comes from an accessor.

**Data.**

- Without a function before them, a source's constants are sorted by size. After one they keep the source's order.
- A constant that is loaded although its value is plain is defined further down in the source, or has its address taken:
  a number for a `const int &` stands in `.data`.
- `static const char *names[]` stands in `.data`, and with a second `const`, behind the `*`, in `.rodata`.
- Vtables come out in the reverse order of the definitions of their classes. So the order of the `#include` lines is
  part of the match.

## A header's constants in every source

A header can define constants, and each source that includes it gets its own copy at the start of its `.rodata`. Code
then reaches the source's own tables by their distance from that copy, and no table seems to be there. Describe such a
header in `kiloflop.toml`, and `kiloflop match data` finds each copy and what lies behind it:

```toml
[[match.header_data]]
header = "farm/messages.hpp"
words = [0, 4, 0, 0, 0, 3, 0, 0]
```

`header` is what to write behind `#include`, and `words` is the copy, 32 bits each. A game without such headers needs no
settings.
