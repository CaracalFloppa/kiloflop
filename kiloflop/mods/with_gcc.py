"""`kiloflop mod --gcc`: the game's own code and the mods compiled by GCC, and linked by GNU ld as `ninja gcc` does.

Here GCC compiles the game again, because it needs other flags than in `ninja gcc`:

- What a mod replaces must not be inlined into other functions of its file, or they would still have the game's.
- What a mod shares must be in memory, also if its file alone wouldn't need it there.
- A mod's ROM can have code that is smaller or faster than usual: --gcc-flags and --gcc-fast-flags.
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path

from kiloflop.build.place import linked_files, own_sources
from kiloflop.errors import UserError
from kiloflop.formats.elf import ObjectFile, Section, write_object
from kiloflop.game import Game
from kiloflop.gcc.compile import compile_with_gcc, gcc_flags
from kiloflop.gcc.headers import write_headers
from kiloflop.gcc.link import COPY, WRAPPED_COPY, fast_copy, link_objects, own_objects, write_module, write_modules
from kiloflop.gcc.objects import write_for_gnu
from kiloflop.gcc.script import LOADED, OwnObject
from kiloflop.gcc.version import missing_version
from kiloflop.mods.declarations import Declarations, Shared
from kiloflop.mods.description import Mod, Source
from kiloflop.mods.objects import GameObject, Program, static_name

ITCM_END = 0x0200_0000                          # the ITCM is the 32 KB before it
SHF_MERGE, SHF_STRINGS, SHF_GROUP = 0x10, 0x20, 0x200
KEEP_WHOLE = ["-flive-patching=inline-only-static", "-fno-section-anchors"]


@dataclass(frozen=True)
class GccOptions:
    flags: tuple[str, ...]                  # for the game's code
    fast_flags: tuple[str, ...]             # for sources with functions in the fast memory


@dataclass
class GccGame:
    """The game's own sources, compiled into `folder`."""
    game: Game
    folder: Path
    options: GccOptions
    own: list[OwnObject] = field(default_factory=list)
    replaced: dict[str, OwnObject] = field(default_factory=dict)    # the original compiler's object -> GCC's
    fast_copy: OwnObject | None = None                              # Kiloflop's memcpy, unless a mod has its own

    def compile(self, mods: list[Mod], declared: Declarations) -> None:
        if missing := missing_version():
            raise UserError(f"--gcc {missing}.", "Arm's website and most Linux distributions have it.")
        write_headers(self.game, self.folder / "include")
        self.own, self.replaced = own_objects(self.folder, self.game)
        self.fast_copy = None if COPY in declared.replaced else fast_copy(self.folder, self.game)
        fast = {name for mod in mods for name in mod.fast_memory}
        jobs = []
        for source in own_sources(self.game, linked_files(self.game.modules)):
            plan = json.loads((self.game.build / "plan" / f"{source}.json").read_text(encoding="utf-8"))
            names = [name for part in plan["objects"] for _, name, _ in part["symbols"]]
            is_fast = any(part["module"] == "itcm" for part in plan["objects"])
            shared = [each for each in declared.shared if is_shared_from(each, source, names)]
            flags = gcc_flags(source, self.game.compile_settings(source).flags, (self.folder / "include").as_posix())
            flags += self.options.fast_flags if is_fast or fast & set(names) else self.options.flags
            if shared or declared.replaced.keys() & set(names):
                flags += KEEP_WHOLE
            jobs.append((source, flags, [each.name for each in shared]))
        with ThreadPoolExecutor() as pool:
            errors = [error for error in pool.map(self.compile_one, jobs) if error]
        if errors:
            raise UserError("\n".join(errors), "`ninja gcc` in the game's folder says whether that is so without mods.")

    def compile_one(self, job: tuple[str, list[str], list[str]]) -> str:
        source, flags, shared = job
        target = self.folder / "obj" / f"{source}.o"
        target.parent.mkdir(parents=True, exist_ok=True)
        path = self.game.root / source
        if shared:                          # one that is static inside a function can't be named here
            wrapper = target.with_suffix(".cpp")
            wrapper.write_text(f'#include "{path.as_posix()}"\n' + "".join(
                f"extern __typeof__({name}) {name} __attribute__((used));\n" for name in shared), encoding="utf-8")
            if not compile_with_gcc(wrapper, target, flags):
                return ""
        return compile_with_gcc(path, target, flags)

    def program(self, mods: dict[Source, ObjectFile]) -> Program:
        """What `Program.read` gives for the original compiler's objects."""
        link, objects, seen = self.game.build / "link", [], set()
        for name in (link / "objects.txt").read_text(encoding="utf-8").splitlines():
            own = self.replaced.get(name)
            if own is None:
                objects.append(GameObject(name, ObjectFile.read(link / name), "", self.module_of(name)))
            elif own.path not in seen:
                seen.add(own.path)
                source = Path(own.path).relative_to(self.folder / "obj").as_posix().removesuffix(".o")
                objects.append(GameObject(own.path, read_plain(Path(own.path)), source,
                                          "main" if own.module == "ARM9" else own.module.lower(), by_gcc=True))
        if self.fast_copy:
            self.own.append(self.fast_copy)
            contents = read_plain(Path(self.fast_copy.path))
            objects.append(GameObject(self.fast_copy.path, contents, "", "main", by_gcc=True))
        return Program(objects, mods, wrapped={COPY: WRAPPED_COPY} if self.fast_copy else {}).with_owners()

    def module_of(self, name: str) -> str:
        return self.modules_by_object.get(name) or self.modules_by_object.get(name.removeprefix("delinks/"), "")

    @cached_property
    def modules_by_object(self) -> dict[str, str]:
        return {file.object_path: file.module.name for file in linked_files(self.game.modules)}

    def fast_memory_used(self, program: Program, script: str) -> int:
        """How much of the ITCM the game fills. GCC's functions have other sizes than the original compiler's."""
        contents = re.search(r"^ +\.itcm : \{(.*?)\} > ITCM", script, re.M | re.S)[1]
        listed = set(re.findall(r"(\S+\.o)\((\S+)\)", contents))
        names = {own.path: own.in_fast_memory.get("ITCM", ()) for own in self.own}
        return sum(section.size + 3 & ~3 for each in program.game for section in each.contents.sections
                   if (Path(each.path).name, section.name) in listed and not each.by_gcc
                   or any(section.name == f"{kind}.{name}" for name in names.get(each.path, ()) for kind in LOADED))

    @property
    def names_in_fast_memory(self) -> set[str]:
        return {name for own in self.own for names in own.in_fast_memory.values() for name in names}

    def link(self, program: Program, mods: dict[Path, str], script: str, overlays: list[str]) -> None:
        """Write what changed, and link everything."""
        objects, others, moved = {}, {}, {}
        for number, each in enumerate(program.game):
            if not each.by_gcc:
                path = self.folder / "others" / each.path
                write_for_gnu(each.contents, path)
                others[path.name] = path.as_posix()
            elif each.changed:
                path = self.folder / "changed" / f"{number}_{Path(each.path).name}"
                write_plain(each.contents, path)
                moved[each.path] = path.as_posix()
            else:
                path = Path(each.path)
            objects[path.as_posix()] = in_script(each.module) if each.by_gcc else ""
        own = [replace(each, path=moved.get(each.path, each.path)) for each in self.own]
        with_thumb = "-mthumb" in (*self.options.flags, *self.options.fast_flags)
        objects |= {path.as_posix(): in_script(module) for path, module in mods.items()}
        link_objects(self.folder, self.game, script, objects, others, own, with_thumb, bool(self.fast_copy))
        linked = ObjectFile.read(self.folder / "game.elf")
        end = next(symbol.offset for symbol in linked.symbols if symbol.name == "ITCM_TEXT_END")
        if end > ITCM_END:                      # GNU ld doesn't check this
            raise UserError(f"The fast memory is {end - ITCM_END:,} bytes too full. "
                            "Take functions out of the mod's list,\nor make the game's code smaller with "
                            "--gcc-fast-flags=-Os.")
        write_modules(self.folder / "build", self.game.modules, linked)
        for name in overlays:
            write_module(linked, name, self.folder / "build" / f"arm9_{name}.bin")


def in_script(module: str) -> str:
    return "ARM9" if module == "main" else module.upper()


def is_shared_from(shared: Shared, source: str, names: list[str]) -> bool:
    stem = Path(source).stem
    if shared.file:
        return Path(source).name == shared.file
    return any(static_name(name, stem) == shared.name for name in names)


def read_plain(path: Path) -> ObjectFile:
    """GCC's object, but without its groups and its lists of equal strings, which only work in an untouched file."""
    made = ObjectFile.read(path)
    for section in made.sections:
        section.flags &= ~(SHF_MERGE | SHF_STRINGS | SHF_GROUP)
    return made


def write_plain(made: ObjectFile, path: Path) -> None:
    sections: list[Section] = [section for section in made.sections if section.is_loaded]
    symbols = [symbol for symbol in made.symbols if symbol.section is None or symbol.section in sections]
    write_object(path, sections, symbols, made.machine_flags, addends_in_place=True)
