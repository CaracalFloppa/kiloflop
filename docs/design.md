# The design

Kiloflop follows a few rules. Each one takes the place of code that would otherwise have to be written, and of special
cases that nobody can remember. When a change needs an exception to one of them, look at the rule first.

**The build is a graph, and ninja runs it.** `graph.py` lists every step with the files it reads and writes. ninja then
answers the hard question, "what is out of date?", for the build, the checks and everything else. So Kiloflop has no
cache, no lock and no scheduler, and doing nothing takes no time.

**A step never changes a file that another step made.** The compiler writes one object, and `fit.py` writes another
beside it. Every file has one origin, so you can look at each stage by itself, and ninja can tell what is new.

**Only you run ninja.** ninja keeps a record of what it built, and is not made for two at a time. What has to work
beside it, such as objdiff at every save, builds its one source without ninja and keeps no record:
`build/one_source.py`.

**The addresses decide what goes into the game.** `delinks.txt` and `symbols.txt` say what is at each address. Each part
of a compiled object goes where they put it, takes the name they have, and is left out if they don't know it and nothing
uses it. The original linker left things out by its own rules. This one rule gives the same result, without a list of
what was left out.

**What differs between games is config.** Kiloflop's code never asks which game it builds. Something that only one game
needs is a setting that `docs/config.md` describes, or it is a sign that a rule is wrong.

**A game names a version of Kiloflop, and carries no copy.** One line in `requirements.txt` is the version. A fix is
made once, here, and taking it is a change of that line, which anyone can review.

**Every download is pinned.** What pip brings has a fixed version, and everything else its SHA-256 or its commit in a
file. The same checkout gives the same bytes on
any computer, next year too, or stops with an error. A hash can't keep an address alive, though, and the compilers all
come from a single one. `setup` never downloads again what it has, so keep a copy of `toolchain/`. If an address is
gone, any other copy of the file will do, for the hash shows that it is the same: correct the `url` in
`setup/downloads.toml`.

**Checks only read.** They never repair what they look at, so running them is always safe, and a check that passes has
said something about the files you have. `kiloflop fix` is the one command that repairs, and only the layout of the
code.

**A check has five results, and none of them is silence.** It passed, failed, was counted, was skipped for a reason, or
is itself broken. Counted means that it found problems which the game's config only wants to know the number of, so
`ninja check` doesn't fail. If it found nothing to look at, it was skipped. A check that
quietly looks at nothing is worse than none.

**An exception to a check stands in the code it is about, with its reason.** A list of exceptions in another file
outlives them. Two checks have such lists, in the game's own settings. For `names`, a word can be right in hundreds of
places, or in a file that holds no code. `addresses` finds numbers in compiled code, also in that of libraries, where
nobody can write a comment. So it says when an exception is for nothing any more.

**Everything can move.** A decompilation is there to be changed, and a change moves what comes after it. So the code has
to say `s_eggs` and never `0x02123456`, and a number in that place is as wrong as a wrong byte: the `addresses` check
fails. What it looks for can't be complete, so `kiloflop shift` moves the whole game at once, and somebody can play
that.

**Nothing generated is committed.** What a program can write again is written to `build/`, and published from there if
people should see it. A generated file in git conflicts in every merge, and tells nobody anything new.

**An error says what is wrong, where, and what to do next.** The person who reads it has often never seen Kiloflop's
code. `UserError` takes these as its two arguments: the problem and the fix.

**A mod is linked into the finished game, and never built into its folder.** `kiloflop mod` starts from the objects that
`ninja` left, changes copies of a few of them, adds the mod's own, and links once more in a folder of its own. There
are other ways. Two mods that edit the game's source have to be merged, with each other and with every change in the
decompilation, but a mod that replaces a function by its name only depends on that name. And who patches the finished
ROM has to find free memory and write jumps by hand, which the linker does here.

So a mod says what it replaces, and the linker does the rest. To replace a function is to rename it in a copy of its
object: `lay` becomes `lay_native`. The mod defines a new `lay`, every caller reaches that one, and the mod can still
call `lay_native`. The game's folder stays a checkout that matches, for the next mod and for the decompilation. And as
the link takes seconds, nothing has to be kept from one build of a mod to the next: each starts from nothing.

This code is here, and not in each mod, because it reads the files between the build's steps. When those change, it
changes with them.
