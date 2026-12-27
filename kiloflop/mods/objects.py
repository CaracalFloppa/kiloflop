"""Put a mod into the game's objects. Nothing here writes to the game's folder: the objects are changed in memory, and
build.py writes those that changed into the mod's own.

To replace `lay`, three symbols change:

    the game's object    defines lay                 defines lay_native, and uses lay itself
    other objects        use lay                     stay as they are, and now reach the mod's
    the mod's object     defines lay, uses lay_native

A class is replaced by its table of virtual functions, which the constructor puts into each object. The mod's table
takes the name of the game's.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from kiloflop.build.place import linked_files
from kiloflop.errors import UserError
from kiloflop.formats.dsd import read_symbols
from kiloflop.formats.elf import Binding, ObjectFile, Section, Symbol, SymbolKind, write_object
from kiloflop.game import Game
from kiloflop.gcc.original import rename_for_original, used_from_elsewhere
from kiloflop.gcc.script import ARITHMETIC
from kiloflop.mods.declarations import Declarations, Shared
from kiloflop.mods.description import Mod, Source
from kiloflop.mods.names import NATIVE, native_name, plain_name, read_name, thunk_target, vtable_name


@dataclass(eq=False)
class GameObject:
    path: str                           # inside build/link
    contents: ObjectFile
    source: str                         # the file it was made from, or "" for a part cut from the ROM
    module: str
    changed: bool = False
    by_gcc: bool = False


@dataclass
class Program:
    """All objects of the game, and the mods'."""
    game: list[GameObject]
    mods: dict[Source, ObjectFile]
    owners: dict[str, tuple[GameObject, Symbol]] = field(default_factory=dict)      # of what the game defines
    wrapped: dict[str, str] = field(default_factory=dict)       # a function -> the one that gets the calls of it

    @classmethod
    def read(cls, game: Game, mods: dict[Source, ObjectFile]) -> Program:
        folder = game.build / "link"
        files = {file.object_path: file for file in linked_files(game.modules)}
        objects = []
        for path in (folder / "objects.txt").read_text(encoding="utf-8").splitlines():
            file = files.get(path) or files.get(path.removeprefix("delinks/"))
            objects.append(GameObject(path, ObjectFile.read(folder / path), file.entry.source if file else "",
                                      file.module.name if file else ""))
        return cls(objects, mods).with_owners()

    def with_owners(self) -> Program:
        for each in self.game:
            for symbol in defined_in(each.contents):
                self.owners.setdefault(symbol.name, (each, symbol))
        return self

    def owner_of(self, name: str) -> tuple[Source, Symbol] | None:
        """The mod's definition of a name."""
        return next(((source, symbol) for source, made in self.mods.items() for symbol in defined_in(made)
                     if symbol.name == name), None)


def defined_in(made: ObjectFile) -> Iterator[Symbol]:
    """What an object defines for others."""
    return (symbol for symbol in made.symbols
            if symbol.section and symbol.binding != Binding.LOCAL and not symbol.is_mapping)


def add_mods(program: Program, declared: Declarations, mods: list[Mod]) -> list[str]:
    """Do all that the mods declare. Returns a line about each thing done."""
    use_the_games_names(program, declared)
    leave_out_second_constructors(program, declared)
    leave_out_copies(program)
    replace_second_entries(program, declared)
    check_names(program, declared, mods)
    report = [replace(program, name) for name in declared.replaced if program.owner_of(name)]
    report += [subclass(program, patch, base, sources) for (patch, base), sources in declared.subclasses.items()
               if program.owner_of(vtable_name(patch))]
    report += [share(program, shared, sources[0]) for shared, sources in declared.shared.items()]
    use_other_constructors(program)
    rename_uses(program)
    return report


# ------------------------------------------------------------------------------------------------ what the mods define

def use_the_games_names(program: Program, declared: Declarations) -> None:
    """GCC's name for a function that takes a size differs from the original compiler's. The game's objects decide."""
    def key(name: str) -> tuple:
        return read_name(name).prefix, read_name(name).function, name.replace("m", "j")

    alike = {key(name): name for name in program.owners if name.startswith("_Z")}
    for made in program.mods.values():
        for symbol in defined_in(made):
            if symbol.name.startswith("_Z") and symbol.name not in program.owners:
                symbol.name = alike.get(key(symbol.name), symbol.name)
    declared.replaced = {name if name in program.owners else alike.get(key(name), name): sources
                         for name, sources in declared.replaced.items()}


def leave_out_second_constructors(program: Program, declared: Declarations) -> None:
    """GCC gives a constructor or a destructor two names, C1 and C2, where the game from the original compiler often has
    only the first. A mod for both kinds of build replaces both."""
    for name in list(declared.replaced):
        first = re.sub(r"([CD])2E", r"\g<1>1E", name)
        if name not in program.owners and first in program.owners and first in declared.replaced:
            del declared.replaced[name]


def replace_second_entries(program: Program, declared: Declarations) -> None:
    """Replacing a function replaces its second entries: see names.py. The compiler makes them with it."""
    for made in program.mods.values():
        for symbol in defined_in(made):
            target = thunk_target(symbol.name)
            if target in declared.replaced and symbol.name in program.owners:
                declared.replaced.setdefault(symbol.name, declared.replaced[target])


def leave_out_copies(program: Program) -> None:
    """A mod's object has copies of the inline functions that it calls, and of the tables of the game's classes that it
    has functions of. Use the game's own, or else the first mod's."""
    seen = set()
    for made in program.mods.values():
        for symbol in list(defined_in(made)):
            is_copy = symbol.binding != Binding.GLOBAL
            if symbol.name in program.owners and (is_copy or symbol.name.startswith("_ZTV")) or (
                    is_copy and symbol.name in seen):
                section = symbol.section
                symbol.section, symbol.offset, symbol.size, symbol.binding = None, 0, 0, Binding.GLOBAL
                if not any(other.section is section and other.is_named for other in made.symbols):
                    made.sections.remove(section)
                    made.symbols = [other for other in made.symbols if other.section is not section]
            elif is_copy:
                seen.add(symbol.name)


def check_names(program: Program, declared: Declarations, mods: list[Mod]) -> None:
    """Everything a mod can get wrong about names, in one error."""
    written_for = {mod.name: mod.decomp for mod in mods if mod.decomp}
    defined: dict[str, Source] = {}
    clashes: dict[tuple[Source, Source], list[str]] = {}
    problems = []
    for source, made in program.mods.items():
        for symbol in defined_in(made):
            name = symbol.name
            if symbol.binding != Binding.GLOBAL:
                continue
            if name in defined:
                clashes.setdefault((defined[name], source), []).append(name)
            elif name in program.owners and name not in declared.replaced:
                problems.append(f"{source} defines {name}, which the game has too. To replace the game's, write "
                                f"MOD_REPLACES({name}); if you didn't mean to, call yours something else.")
            elif read_name(name).function.endswith(NATIVE):
                problems.append(f"{source} defines {name}. Names that end in {NATIVE} are for what a mod replaces.")
            defined.setdefault(name, source)
    for (first, second), names in clashes.items():
        problems.append(f"{first} and {second} both define:\n  " + "\n  ".join(names) + "\nOnly one mod can replace a "
                        "function. Leave one mod out, or give new functions and classes another name.")
    patches: dict[str, list[str]] = {}
    for (patch, base), sources in declared.subclasses.items():
        if program.owner_of(vtable_name(patch)):
            patches.setdefault(base, []).append(f"  {patch} of {sources[0]}")
    problems += [f"Several classes take the place of {base}:\n" + "\n".join(lines) + "\nOnly one can."
                 for base, lines in patches.items() if len(lines) > 1]
    for name, sources in declared.replaced.items():
        for source in sources:
            if name not in program.owners:
                commit = written_for.get(source.mod)
                problems.append(f"{source} replaces {name}, but the game has nothing of that name. It may have another "
                                "name now" + (f": this mod was written for commit {commit}." if commit else "."))
        if name in program.owners and name not in defined:
            problems.append(f"{sources[0]} says MOD_REPLACES({name}) but doesn't define it.")
    if problems:
        raise UserError("\n".join(problems))


# --------------------------------------------------------------------------------------------- what happens to the game

def rename_definition(each: GameObject, definition: Symbol) -> list[str]:
    """Call the game's version `..._native`, and let its own object use the new one as well. A function can have second
    names, for the same place: they go along. Returns all names it had."""
    each.changed = True
    names = {}
    for symbol in list(defined_in(each.contents)):
        if (symbol.section, symbol.offset) == (definition.section, definition.offset):
            names[symbol] = Symbol(symbol.name)
            symbol.name = native_name(symbol.name)
    for section in each.contents.sections:
        for relocation in section.relocations:
            relocation.symbol = names.get(relocation.symbol, relocation.symbol)
    each.contents.symbols += names.values()
    return [symbol.name for symbol in names.values()]


def replace(program: Program, name: str) -> str:
    source, symbol = program.owner_of(name)
    each, definition = program.owners[name]
    names = rename_definition(each, definition)
    if name not in names:                   # it is only a second name in symbols.txt, which the object doesn't have
        add_names(each.contents, definition, [native_name(name)])
    add_names(program.mods[source], symbol, [other for other in names if other != name])
    return f"{source} replaces {name}"


def add_names(made: ObjectFile, symbol: Symbol, names: list[str]) -> None:
    """Give a function or variable more names. They have no size, or the linker would count it twice."""
    for name in names:
        used = next((other for other in made.symbols if other.name == name and other.section is None), None)
        if used:
            used.section, used.offset, used.kind = symbol.section, symbol.offset, symbol.kind
        else:
            made.symbols.append(Symbol(name, symbol.section, symbol.offset, 0, symbol.kind))


def share(program: Program, shared: Shared, source: Source) -> str:
    """Let other objects use something `static`."""
    wanted = PurePosixPath(shared.file).stem if shared.file else None
    found = []
    for each in program.game:
        if shared.file and PurePosixPath(each.source).name != shared.file:
            continue
        found += [(each, symbol) for symbol in each.contents.symbols
                  if symbol.section and symbol.section.is_loaded and symbol.binding == Binding.LOCAL
                  and symbol.is_named and static_name(symbol.name, wanted) == shared.name]
    if not found and shared.name in program.owners and not shared.file:
        return f"{source} uses {shared.name}, which is not static"
    if len(found) != 1:
        files = "".join(f"\n  {each.source or each.path}" for each, _ in found)
        raise UserError(f"{source} shares {shared.name}, but {len(found)} files of the game have a static of that name"
                        f"{' and are called ' + shared.file if shared.file else ''}.{files}",
                        f"Say which: MOD_SHARES(File.cpp, {shared.name})." if found else
                        "It may have another name now, or be in another file.")
    (each, symbol), = found
    each.changed = True
    add_names(each.contents, symbol, [shared.symbol])
    return f"{source} uses {shared.name} of {each.source or each.path}"


def static_name(name: str, file: str | None) -> str:
    """A static that is not alone in its module with its name has its file's before it: see build/fit.py."""
    name = plain_name(name)
    return name.removeprefix(f"{file}$") if file else name


def subclass(program: Program, patch: str, base: str, sources: list[Source]) -> str:
    """Make the mod's class `patch` take the place of the game's class `base`."""
    table, new_table = vtable_name(base), vtable_name(patch)
    source, new_symbol = program.owner_of(new_table)
    made = program.mods[source]
    if table not in program.owners:
        added = next((other for other, made in program.mods.items()
                      if any(symbol.name == table for symbol in defined_in(made))), None)
        raise UserError(f"{source}: MOD_SUBCLASS({patch}, {base}): the game has no class {base} with virtual functions"
                        + (f". {added} adds it" if added and added != source else "") + ".",
                        "Only a class of the game can be replaced.")
    each, symbol = program.owners[table]
    old, new = slots(each.contents, symbol), slots(made, new_symbol)
    if len(old) != len(new):
        raise UserError(f"{source}: {patch} has {len(new) - 2} virtual functions, and {base} has {len(old) - 2}.",
                        "A class that takes the place of another can't add any.")
    own = f"_ZN{len(patch)}{patch}"
    destructors = {f"{own}{kind}Ev": f"_ZN{len(base)}{base}{kind}Ev" for kind in ("D0", "D1", "D2")}
    if any(symbol.name in destructors for symbol in defined_in(made)):
        raise UserError(f"{source}: {patch} defines a destructor.", f"Declare it, `~{patch}();`, after the other "
                        "functions and without a body: the game's frees the object.")
    overridden = {before for before, after in zip(old, new, strict=True)
                  if before and after != before and after.startswith(own) and after not in destructors}
    check_direct_calls(program, source, patch, {name for name in overridden if read_name(name).owner == base})

    for symbol in made.symbols:
        symbol.name = destructors.get(symbol.name, symbol.name)
    names = rename_definition(each, program.owners[table][1])
    add_names(made, new_symbol, names)
    functions = ", ".join(sorted(read_name(name).function for name in overridden))
    return f"{source} makes every {base} a {patch}, which has its own {functions}"


def slots(made: ObjectFile, table: Symbol) -> list[str]:
    """What each word of a table points to, "" for nothing."""
    words = [""] * (table.size // 4)
    for relocation in table.section.relocations:
        if 0 <= relocation.offset - table.offset < table.size:
            words[(relocation.offset - table.offset) // 4] = relocation.symbol.name
    return words


def check_direct_calls(program: Program, source: Source, patch: str, functions: set[str]) -> None:
    """Where the compiler knew an object's class, it called the function without looking at the table."""
    calls = []
    for each in program.game:
        for section in each.contents.sections:
            for relocation in section.relocations:
                if relocation.symbol.name in functions:
                    user = function_at(each.contents, section, relocation.offset)
                    if not user.startswith("_ZTV"):
                        calls.append(f"  {user} calls {relocation.symbol.name}")
    if calls:
        raise UserError(f"{source}: the game calls these without looking at the object's class, so {patch}'s would not "
                        "run:\n" + "\n".join(sorted(set(calls))), "Use MOD_REPLACES for them.")


def function_at(made: ObjectFile, section: Section, offset: int) -> str:
    return next((symbol.name for symbol in made.symbols
                 if symbol.section is section and symbol.is_named and symbol.kind != SymbolKind.NONE
                 and symbol.offset <= offset < symbol.offset + max(symbol.size, 1)), section.name)


# --------------------------------------------------------------------------------------------------- what the mods use

def use_other_constructors(program: Program) -> None:
    """A mod's subclass calls the constructor for the base part of an object (C2). The game often kept only the one
    for a whole object (C1). Without virtual base classes, the two do the same."""
    for made in program.mods.values():
        for symbol in used_from_elsewhere(made):
            other = re.sub(r"([CD])2E", r"\g<1>1E", symbol.name)
            if symbol.name not in program.owners and other in program.owners:
                symbol.name = other


def rename_uses(program: Program) -> None:
    """GCC's names for what the original compiler calls something else."""
    names = {symbol.name for each in program.game for symbol in defined_in(each.contents)}
    names |= {symbol.name for made in program.mods.values() for symbol in defined_in(made)}
    for made in program.mods.values():
        rename_for_original(made, ARITHMETIC, names)


def check_thumb_calls(program: Program, game: Game) -> None:
    """The original linker makes no way from GCC's ARM code to the game's few functions in Thumb code."""
    thumb = {symbol.name for module in game.modules for symbol in read_symbols(module.symbols) if symbol.is_thumb}
    calls = [f"  {source} calls {symbol.name}" for source, made in program.mods.items()
             for symbol in used_from_elsewhere(made) if symbol.name in thumb]
    if calls:
        raise UserError("These functions of the game are Thumb code, which --hybrid can't call:\n" + "\n".join(calls),
                        "Build without --hybrid, or call them from a function in a .s file.")


def write_changed(program: Program, link: Path, folder: Path) -> list[Path]:
    """Write the objects that changed. Returns the game's objects, in the linker's order."""
    paths = []
    for each in program.game:
        if each.changed:
            path = folder / PurePosixPath(each.path).name
            write_object(path, each.contents.sections, each.contents.symbols, each.contents.machine_flags)
            paths.append(path)
        else:
            paths.append(link / each.path)
    return paths
