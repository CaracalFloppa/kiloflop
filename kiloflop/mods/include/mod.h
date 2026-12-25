#ifndef MOD_H
#define MOD_H

/* What a mod's source says about the game's code. The compiler makes nothing of these lines: `kiloflop mod` reads
 * them. Kiloflop's docs/mods.md has an example of each. */

/* This file has a new version of a function of the game. `name` is what symbols.txt calls it. The game's own version
 * can still be called: name_native, or for the member Chicken::lay the member Chicken::lay_native. */
#define MOD_REPLACES(name) struct mod_replaces_##name

/* Every object of the game's class Base becomes one of this file's class Patch, whose functions the game then calls.
 * Patch can call the game's as Base::lay(). It adds no variables and no virtual functions, and it declares its
 * destructor after the others, without a body: the game's frees the object. */
#define MOD_SUBCLASS(Patch, Base) typedef char mod_subclass_##Patch[sizeof(Patch) == sizeof(Base) ? 1 : -1]

/* This file uses something `static` in one of the game's files. MOD_SHARES(name) when one file has a static of that
 * name, and then declare it `extern`. MOD_SHARES(File.cpp, name) says which file, and then declare it `extern` in the
 * namespace File_cpp. */
#define MOD_SHARES(...) struct mod_shares

#endif
