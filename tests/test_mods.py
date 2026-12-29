"""How a mod takes its place in the game's objects. No compiler is needed: the objects are made here."""
from __future__ import annotations

import argparse
import json
import re
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from kiloflop.errors import UserError
from kiloflop.formats.dsd import Module
from kiloflop.formats.elf import (
    SHF_ALLOC,
    SHF_EXECUTE,
    SHT_NOBITS,
    SHT_PROGBITS,
    Binding,
    ObjectFile,
    Relocation,
    Section,
    Symbol,
    SymbolKind,
)
from kiloflop.mods.addresses import check_addresses
from kiloflop.mods.build import add_arguments, build_mods
from kiloflop.mods.declarations import read_declarations
from kiloflop.mods.description import Mod, Source, read_mods
from kiloflop.mods.memory import (
    CACHE_PART,
    add_block,
    cache_padding,
    check_memory,
    fill_fast_memory,
    order_code,
    place_mods,
)
from kiloflop.mods.names import native_name, plain_name
from kiloflop.mods.objects import GameObject, Program, add_mods, defined_in
from kiloflop.mods.overlays import add_overlays

SCRIPT = "*(.text.new.main)\n*(.data.new.main)\n*(.bss.new.main)\n*(.text.new.itcm)\n"


def made(*functions: tuple, kind: str = ".text") -> ObjectFile:
    """An object. Each function is (name, what it uses, size, binding), and all but the name can be left out."""
    contents, symbols = ObjectFile(0, [], []), {}
    for name, uses, size, binding in ((*each, *((), 4, Binding.GLOBAL)[len(each) - 1:]) for each in functions):
        flags = SHF_ALLOC | (SHF_EXECUTE if kind == ".text" else 0)
        section = Section(kind, SHT_NOBITS if kind == ".bss" else SHT_PROGBITS, flags, size, 4, bytes(size))
        symbol_kind = SymbolKind.FUNCTION if kind == ".text" else SymbolKind.OBJECT
        symbols[name] = Symbol(name, section, 0, size, symbol_kind, binding)
        section.relocations = [(4 * index, use) for index, use in enumerate(uses)]
        contents.sections.append(section)
    for section in contents.sections:
        section.relocations = [
            Relocation(offset, 2, symbols.setdefault(use, Symbol(use, binding=Binding.GLOBAL)), 0)
            for offset, use in section.relocations]
    contents.symbols = list(symbols.values())
    return contents


def uses(contents: ObjectFile) -> list[str]:
    return [relocation.symbol.name for section in contents.sections for relocation in section.relocations]


class ModTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()             # Windows can give it as C:\Users\RUNNER~1
        self.sources: list[Source] = []

    def mod(self, name: str, sources: dict[str, str], **settings) -> Path:
        folder = self.folder / name
        for path, text in sources.items():
            (folder / "code/src" / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / "code/src" / path).write_text(text)
        folder.mkdir(exist_ok=True)
        (folder / "mod.json").write_text(json.dumps({"id": name, **settings}))
        return folder

    def source(self, mod: str, text: str) -> Source:
        return read_mods([self.mod(mod, {"arm9/hens.cpp": text})], set(), set(), None)[0].sources[0]

    def program(self, game: dict[str, ObjectFile], mods: dict[Source, ObjectFile]) -> Program:
        objects = [GameObject(f"{Path(source).stem}.o", contents, source, "main") for source, contents in game.items()]
        program = Program(objects, mods)
        for each in objects:
            for symbol in defined_in(each.contents):
                program.owners[symbol.name] = (each, symbol)
        return program

    def add(self, program: Program) -> list[str]:
        return add_mods(program, read_declarations(list(program.mods)), [])


class DescriptionTest(ModTest):
    def setUp(self):
        super().setUp()
        self.hens = self.mod(
            "hens", {"arm9/hens.cpp": "", "arm9/debug_box.cpp": "", "arm9/feathers.cpp": "", "arm9/old.cpp": ""},
            switches={"debug": {"sources": ["*/debug*"]},
                      "feathers": {"sources": ["*/feathers*"], "needs": ["debug"], "macro": "FEATHERS"}},
            leave_out=[{"sources": ["*/old*"]}], unknown="to Kiloflop")

    def read(self, extra=(), without=(), only=None) -> tuple[list[str], tuple[str, ...]]:
        mod, = read_mods([self.hens], set(extra), set(without), only)
        return [source.path.stem for source in mod.sources], mod.macros

    def test_switches(self):
        self.assertEqual(self.read(), (["hens"], ()))
        self.assertEqual(self.read(extra=["feathers"]), (["debug_box", "feathers", "hens"], ("MOD_DEBUG", "FEATHERS")))
        self.assertEqual(self.read(only={"feathers"}), (["feathers"], ()))

    def test_errors(self):
        for arguments, message in (({"extra": ["egg"]}, 'no mod has a switch "egg"'),
                                   ({"extra": ["feathers"], "without": ["debug"]}, "another switch needs it"),
                                   ({"only": {"cow"}}, "source called cow")):
            with self.subTest(message), self.assertRaisesRegex(UserError, f"(?i){message}"):
                self.read(**arguments)
        with self.assertRaisesRegex(UserError, "Two mods have the id hens"):
            read_mods([self.hens, self.hens], set(), set(), None)


    def test_a_switch_that_is_only_a_macro(self):
        mod, = read_mods([self.mod("hens", {}, build_switches=["loud"])], set(), set(), None)
        self.assertEqual(mod.macros, ("MOD_LOUD",))

    def test_sources_for_builds_with_gcc_or_without(self):
        sources = {f"arm9/{name}.cpp": "" for name in ("hens", "gcc_copy", "old_copy", "smooth")}
        folder = self.mod("coop", sources, leave_out=[{"sources": ["*/old_copy*"], "with": "gcc"}], switches={
            "gcc": {"sources": ["*/gcc_*"], "macro": "OTHER"}, "smooth": {"sources": ["*/smooth*"], "needs": ["gcc"]}})

        def read(folder, with_gcc, extra=(), without=(), only=None):
            mod, = read_mods([folder], set(extra), set(without), only, with_gcc)
            return [source.path.stem for source in mod.sources], mod.macros

        self.assertEqual(read(folder, False), (["hens", "old_copy"], ()))
        self.assertEqual(read(folder, True), (["gcc_copy", "hens"], ("MOD_GCC",)))
        self.assertEqual(read(folder, True, ["smooth"])[1], ("MOD_GCC", "MOD_SMOOTH"))
        self.assertEqual(read(folder, True, only={"hens"}), (["hens"], ("MOD_GCC",)))
        self.assertEqual(read(self.hens, True), (["hens"], ("MOD_GCC",)))       # one that doesn't mention it
        for message, *arguments in (("can have smooth", False, ["smooth"]), ("Take it out of --with", True, ["gcc"]),
                                    ("Take it out of --with", True, [], ["gcc"])):
            with self.subTest(message), self.assertRaisesRegex(UserError, message):
                read(folder, *arguments)
        with self.assertRaisesRegex(UserError, "Take it out of mod.json"):
            read(self.mod("nest", {}, build_switches=["gcc"]), True)

    def test_a_switch_has_an_order_of_its_own(self):
        """It takes the place of the mod's, and lists for the fast memory add up."""
        folder = self.mod("hens", {}, code_order="usual.txt", fast_memory="usual.txt", switches={
            "speed": {"code_order": "speed.txt", "fast_memory": "speed.txt"}, "quiet": {},
            "smooth": {"code_order": "smooth.txt", "needs": ["speed"]}})
        for name in ("usual", "speed", "smooth"):
            (folder / f"{name}.txt").write_text(f"{name}  # a function\n", encoding="utf-8")
        for extra, order in (((), "usual"), (("quiet",), "usual"), (("speed",), "speed"), (("smooth",), "smooth")):
            with self.subTest(extra):
                self.assertEqual(read_mods([folder], set(extra), set(), None)[0].code_order, (order,))
        self.assertEqual(read_mods([folder], {"speed"}, set(), None)[0].fast_memory, ("usual", "speed"))

    def test_only_a_source_of_the_second_cpu(self):
        mod, = read_mods([self.mod("hens", {"arm9/hens.cpp": "", "arm7/sound.c": ""})], set(), set(), {"sound"})
        self.assertEqual((mod.sources, [source.name for source in mod.second_cpu]), ((), ["arm7/sound.c"]))

    def test_a_source_in_the_wrong_folder(self):
        self.mod("coop", {"arm9/ui/menu.cpp": "", "main/box.cpp": "", "egg.s": "", "arm9/notes.txt": ""})
        with self.assertRaisesRegex(UserError, "no place in the ROM:\n  coop: arm9/ui/menu.cpp\n  coop: egg.s\n"
                                               "  coop: main/box.cpp\nPut them in arm9/"):
            read_mods([self.folder / "coop"], set(), set(), None)
        self.mod("coop", {}, leave_out=[{"sources": ["*/ui/*", "main/*", "egg.s"]}])
        mod, = read_mods([self.folder / "coop"], set(), set(), None)
        self.assertEqual(mod.sources, ())

    def test_sources_beside_the_mods_other_files(self):
        """With `"src": "."`, only the folders of modules are for sources."""
        folder = self.mod("hens", {}, src=".")
        for path in ("arm9/hens.cpp", "host/test.cpp", "build/objects/arm9/hens.s"):
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).touch()
        mod, = read_mods([folder], set(), set(), None)
        self.assertEqual([source.name for source in mod.sources], ["arm9/hens.cpp"])
        (folder / "arm9/ui").mkdir()
        (folder / "arm9/ui/menu.cpp").touch()
        with self.assertRaisesRegex(UserError, "hens: arm9/ui/menu.cpp"):
            read_mods([folder], set(), set(), None)

    def test_a_source_in_the_wrong_language(self):
        for path, message in (("arm9/hens.c", "is C, and a mod's sources are C++"),
                              ("arm7/sound.cpp", "is C++, and the second CPU's sources are C")):
            with self.subTest(path), self.assertRaisesRegex(UserError, re.escape(message)):
                read_mods([self.mod(path.replace("/", "-"), {path: ""})], set(), set(), None)


class BuildTest(ModTest):
    def test_what_has_to_be_there_first(self):
        root = self.folder / "game"
        game = SimpleNamespace(root=root, build=root / "build")
        folder = self.folder / "hens"
        for each in (folder, root):
            each.mkdir()
            (each / "mod.json").write_text('{"id": "hens"}')
        parser = argparse.ArgumentParser()
        add_arguments(parser)
        for arguments, message in (([folder, "--out", root / "src"], "src is a folder of the game's own"),
                                   ([folder, "--out", root / "build"], "build is a folder of the game's own"),
                                   ([root, "--out", root / "build/mod"], "is the game's own folder, and not a mod's"),
                                   ([folder, "--out", root / "build/mod"], "is not built yet.\nRun `ninja` there"),
                                   ([folder, "--out", root / "build/mod", "--gcc"], "is not built yet")):
            with self.subTest(message), self.assertRaisesRegex(UserError, message):
                build_mods(game, parser.parse_args(list(map(str, arguments))))


class AddressesTest(ModTest):
    """The game has `s_eggs` at 0x02000900 and the function `lay` at 0x02000810."""

    def setUp(self):
        super().setUp()
        for name, text in (("delinks", "    .text start:0x02000000 end:0x02000a00 kind:code align:32\n"),
                           ("symbols", "lay kind:function(arm,size=0x20) addr:0x02000810\n"
                                       "s_eggs kind:data(any) addr:0x02000900\n"), ("relocs", "")):
            (self.folder / f"{name}.txt").write_text(text)
        module = Module("main", *(self.folder / f"{name}.txt" for name in ("bin", "delinks", "symbols", "relocs")))
        self.game = SimpleNamespace(modules=[module], start_function="")

    def check(self, text: str, number: int = 0, header: str = "", **settings) -> None:
        folder = self.mod("hens", {"arm9/hens.cpp": text}, **settings)
        (folder / "code/include").mkdir(exist_ok=True)
        (folder / "code/include/hens.hpp").write_text(header)
        contents = made(("table",), kind=".data")
        contents.sections[0].data = number.to_bytes(4, "little")
        mods = read_mods([folder], set(), set(), None)
        check_addresses(self.game, mods, {mods[0].sources[0]: contents})

    def test_a_number(self):
        for arguments, message in ((("int *eggs = (int *)0x02000900;", 0x02000900), "cpp:1: the address 0x02000900 as"),
                                   (("", 0x02000900), "cpp: table has the number 0x02000900, the address of s_eggs"),
                                   (("", 0, "#define EGGS 0x2000904"), "hpp:1: the address 0x2000904 as a number")):
            with self.subTest(message), self.assertRaises(UserError) as failure:
                self.check(*arguments)
            found = re.findall(r"^  hens: code/(?:src/arm9|include)/hens\.(.*)$", str(failure.exception), re.M)
            self.assertEqual(len(found), 1)
            self.assertTrue(found[0].startswith(message), found)

    def test_sources_outside_the_mods_folder(self):
        (self.folder / "shared/arm9").mkdir(parents=True)
        (self.folder / "shared/arm9/cow.cpp").write_text("int *eggs = (int *)0x02000900;")
        with self.assertRaisesRegex(UserError, "hens: ../shared/arm9/cow.cpp:1: the address 0x02000900"):
            self.check("", src="../shared")

    def test_no_address(self):
        self.check("// 0x02000900\nu16 *screen = (u16 *)0x06000000;", 0x02000904)

    def test_an_exception(self):
        row = {"in": "code/src/arm9/hens.cpp", "address": "0x02000900", "reason": "A color."}
        self.check("u32 color = 0x02000900;", 0x02000900, fixed_addresses=[row])
        with self.assertRaisesRegex(UserError, "table has the number"):
            self.check("", 0x02000900, fixed_addresses=[row | {"in": "other"}])
        with self.assertRaisesRegex(UserError, '(?s)"fixed_addresses" has .*Each needs "in", "address" and "reason"'):
            self.check("", fixed_addresses=[row | {"address": 0x02000900}])


class ReplaceTest(ModTest):
    def test_names(self):
        for name, native in (("_ZN7Chicken3layEi", "_ZN7Chicken10lay_nativeEi"), ("_Z4feedv", "_Z11feed_nativev"),
                             ("OS_SetAlarm", "OS_SetAlarm_native"),
                             ("_ZN7ChickennwEj", "_ZN7Chicken19operator_new_nativeEj")):
            self.assertEqual(native_name(name), native)

    def test_replace(self):
        source = self.source("hens", "MOD_REPLACES(lay);\n// MOD_REPLACES(feed);\n")
        game = {"src/Hen.cpp": made(("lay",), ("wake", ["lay"])), "src/Farm.cpp": made(("day", ["lay"]))}
        program = self.program(game, {source: made(("lay", ["lay_native"]))})
        self.assertEqual(self.add(program), ["hens: arm9/hens.cpp replaces lay"])
        hen, farm = program.game
        self.assertEqual([symbol.name for symbol in defined_in(hen.contents)], ["lay_native", "wake"])
        self.assertEqual(uses(hen.contents), ["lay"])
        self.assertTrue(hen.changed)
        self.assertFalse(farm.changed)

    def test_the_games_copy_of_an_inline_function_is_used(self):
        source = self.source("hens", "")
        program = self.program({"src/Hen.cpp": made(("size",))},
                               {source: made(("cluck", ["size"]), ("size", (), 4, Binding.WEAK))})
        self.add(program)
        self.assertEqual([symbol.name for symbol in defined_in(program.mods[source])], ["cluck"])
        self.assertEqual(len(program.mods[source].sections), 1)
        self.assertEqual(uses(program.mods[source]), ["size"])

    def test_second_names(self):
        """symbols.txt can have two names for a function, and a class with two bases has a second entry for one."""
        source = self.source("hens", "MOD_REPLACES(peck);\nMOD_REPLACES(_ZN3Hen4walkEv);")
        entry = "_ZThn4_N3Hen4walkEv"
        program = self.program({"src/Hen.cpp": made(("eat",), ("_ZN3Hen4walkEv",), (entry, ["_ZN3Hen4walkEv"]))},
                               {source: made(("peck",), ("_ZN3Hen4walkEv",), (entry, ["_ZN3Hen4walkEv"]))})
        program.owners["peck"] = program.owners["eat"]
        self.add(program)
        hen = {symbol.name for symbol in defined_in(program.game[0].contents)}
        self.assertEqual(hen, {"eat_native", "peck_native", "_ZN3Hen11walk_nativeEv", native_name(entry)})
        self.assertEqual({symbol.name for symbol in defined_in(program.mods[source])},
                         {"eat", "peck", "_ZN3Hen4walkEv", entry})

    def test_the_two_names_of_a_size(self):
        """The original compiler writes size_t as `m`, and GCC as `j`."""
        source = self.source("hens", "MOD_REPLACES(_ZN3HennwEm);")
        for game, mod in (("_ZN3HennwEj", "_ZN3HennwEj"), ("_ZN3HennwEm", "_ZN3HennwEj")):
            program = self.program({"src/Hen.cpp": made((game,))}, {source: made((mod,))})
            self.assertEqual(self.add(program), [f"hens: arm9/hens.cpp replaces {game}"])

    def test_a_constructor_that_has_two_names_only_with_gcc(self):
        names = ["_ZN3HenC1Ev", "_ZN3HenC2Ev"]
        source = self.source("loud", "".join(f"MOD_REPLACES({name});\n" for name in names))
        for game in (names[:1], names):
            mod = {source: made(*[(name,) for name in names])}
            program = self.program({"hen.cpp": made(*[(name,) for name in game])}, mod)
            self.assertEqual(len(self.add(program)), len(game))
        with self.assertRaisesRegex(UserError, "replaces _ZN3HenC2Ev, but the game has nothing of that name"):
            self.add(self.program({"egg.cpp": made(("_ZN3EggC1Ev",))}, mod))

    def test_names_of_statics(self):
        for name, plain in (("_ZL6s_eggs", "s_eggs"), ("_ZZN3Hen4walkEvE5steps_0", "steps"), ("count.12", "count"),
                            ("s_eggs", "s_eggs")):
            self.assertEqual(plain_name(name), plain)

    def test_share(self):
        source = self.source("hens", "MOD_SHARES(Hen.cpp, s_eggs);")
        game = {f"src/{name}.cpp": made(("s_eggs", (), 4, Binding.LOCAL), kind=".data") for name in ("Hen", "Barn")}
        program = self.program(game, {source: made(("count",))})
        self.add(program)
        hen, barn = program.game
        self.assertEqual([symbol.name for symbol in defined_in(hen.contents)], ["_ZN7Hen_cpp6s_eggsE"])
        self.assertFalse(barn.changed)
        unclear = self.source("eggs", "MOD_SHARES(s_eggs);")
        with self.assertRaisesRegex(UserError, "2 files of the game have a static of that name"):
            self.add(self.program(game, {unclear: made(("count",))}))

    def test_errors(self):
        first, second = self.source("hens", "MOD_REPLACES(lay);"), self.source("eggs", "MOD_REPLACES(lay);")
        game = {"src/Hen.cpp": made(("lay",))}
        with self.assertRaisesRegex(UserError, "hens: arm9/hens.cpp and eggs: arm9/hens.cpp both define:\n  lay"):
            self.add(self.program(game, {first: made(("lay",)), second: made(("lay",))}))
        with self.assertRaisesRegex(UserError, "the game has nothing of that name"):
            self.add(self.program({"src/Hen.cpp": made(("lay_egg",))}, {first: made(("lay",))}))
        with self.assertRaisesRegex(UserError, r"To replace the game's, write MOD_REPLACES\(lay\)"):
            self.add(self.program(game, {self.source("cows", ""): made(("lay",))}))


class SubclassTest(ModTest):
    def table(self, name: str, *functions: str) -> ObjectFile:
        return made((f"_ZTV{len(name)}{name}", ("info", "top", *functions), 8 + 4 * len(functions)), kind=".rodata")

    def test_subclass(self):
        source = self.source("hens", "MOD_SUBCLASS(LoudHen, Hen);")
        game = {"src/Hen.cpp": self.table("Hen", "_ZN3Hen6updateEv"), "src/Farm.cpp": made(("make", ["_ZTV3Hen"]))}
        program = self.program(game, {source: self.table("LoudHen", "_ZN7LoudHen6updateEv")})
        self.assertEqual(self.add(program),
                         ["hens: arm9/hens.cpp makes every Hen a LoudHen, which has its own update"])
        self.assertIn("_ZTV3Hen", [symbol.name for symbol in defined_in(program.mods[source])])

    def test_errors(self):
        game = {"src/Hen.cpp": self.table("Hen", "_ZN3Hen6updateEv")}
        first, second = (self.source(name, f"MOD_SUBCLASS({name}, Hen);") for name in ("Loud", "Calm"))
        with self.assertRaisesRegex(UserError, "Several classes take the place of Hen:\n  Loud of Loud: .*\n  Calm of"):
            self.add(self.program(game, {first: self.table("Loud", "a"), second: self.table("Calm", "b")}))
        with self.assertRaisesRegex(UserError, "Loud has 2 virtual functions, and Hen has 1"):
            self.add(self.program(game, {first: self.table("Loud", "a", "b")}))
        game["src/Farm.cpp"] = made(("day", ["_ZN3Hen6updateEv"]))
        with self.assertRaisesRegex(UserError, "day calls _ZN3Hen6updateEv"):
            self.add(self.program(game, {first: self.table("Loud", "_ZN4Loud6updateEv")}))


class MemoryTest(ModTest):
    def placed(self, contents: ObjectFile) -> Program:
        program = self.program({"src/Hen.cpp": made(("wake", (), 40))}, {self.source("hens", ""): contents})
        place_mods(program, SCRIPT, blocked=[])
        return program

    def with_list(self, *names: str) -> Mod:
        return Mod("hens", self.folder, "", (), (), "WRAM", self.folder, (), (), names, (), None, (), ())

    def test_fast_memory(self):
        contents = made(("lay", ["count"], 100), ("count", (), 20, Binding.LOCAL), ("walk", (), 400))
        program = self.placed(contents)
        report = fill_fast_memory(program, [self.with_list("walk", "lay", "wake")], 0x8000 - 64 - 200)
        self.assertEqual([section.name for section in contents.sections],
                         [".text.new.itcm", ".text.new.itcm", ".text.new.main"])
        self.assertEqual(program.game[0].contents.sections[0].name, ".text.new.itcm")
        self.assertEqual(report, ["hens: 2 of 3 listed functions are in the fast memory, 160 bytes. These did not fit: "
                                  "walk (400)", "40 bytes of the fast memory are left"])
        with self.assertRaisesRegex(UserError, "neither the game nor a mod has such a function"):
            fill_fast_memory(program, [self.with_list("moo")], 0)

    def test_the_name_of_a_wrapped_function_is_for_the_one_that_gets_its_calls(self):
        """With GCC, a list that has memcpy means Kiloflop's: the calls go there."""
        copy = made(("__wrap_memcpy", ["memcpy"], 60))
        program = self.program({"src/Hen.cpp": made(("memcpy", (), 40)), "": copy}, {})
        program.wrapped = {"memcpy": "__wrap_memcpy"}
        report = fill_fast_memory(program, [self.with_list("memcpy")], 0x8000 - 64 - 100)
        self.assertEqual([each.contents.sections[0].name for each in program.game], [".text", ".text.new.itcm"])
        self.assertEqual([each.changed for each in program.game], [False, True])
        self.assertEqual(report[1], "40 bytes of the fast memory are left")

    def test_code_order(self):
        contents = made(("lay", (), 100), ("walk", (), 400), ("count", (), 20))
        program = self.placed(contents)
        program.game = [GameObject(f"obj/{name}.o", each, f"src/{name}.cpp", module, by_gcc=by_gcc)
                        for name, each, module, by_gcc in (
                            ("Hen", made(("wake", ()), ("eat", ())), "main", True),
                            ("Barn", made(("open", ())), "ov001", True), ("Egg", made(("roll", ())), "main", False),
                            ("Nest", made(("build", ()), ("warm", ())), "main", True))]
        fill_fast_memory(program, [self.with_list("count")], 0)
        mod = replace(self.with_list(), code_order=("eat", "moo", "warm", "walk", "count", "open", "roll", "eat"))
        script, report = order_code(program, [mod], SCRIPT, {"warm"})
        self.assertEqual([section.name for section in contents.sections],
                         [".text.new.main", ".text.ordered.2", ".text.new.itcm"])
        self.assertEqual([[section.name for section in each.contents.sections] for each in program.game],
                         [[".text", ".text.ordered.0"], [".text"], [".text"], [".text", ".text"]])
        self.assertEqual([each.changed for each in program.game], [True, False, False, False])
        self.assertEqual(report, ["2 of 6 functions are in the order of the mods' lists"])
        before, after = script.split("*(.text.new.main)")
        self.assertEqual(before.splitlines()[:4],
                         [". = ALIGN(32);", "*(.text.ordered.0)", ". = ALIGN(4);", "*(.text.ordered.1)"])
        self.assertEqual("*(.text.new.main)" + after, SCRIPT)
        self.assertEqual(order_code(program, [self.with_list()], SCRIPT, set()), (SCRIPT, []))

    def test_padding(self):
        """The game's own .bss ends at 0x100c, so aligning the second variable takes 16 bytes. That leaves
        4 + 16 + 64 bytes to fill up."""
        contents = made(("eggs", (), 4), ("nests", (), 64), kind=".bss")
        contents.sections[1].alignment = 32
        original = [Symbol("ARM9_BSS_START", None, 0x1000), Symbol("ARM9_BSS_END", None, 0x1020),
                    Symbol("s_hens", None, 0x1008, 4, SymbolKind.OBJECT)]
        padding = cache_padding(self.placed(contents), original, ["main"])
        section, = padding.sections
        self.assertEqual((section.name, 4 + 16 + 64 + section.size), (".bss.new.main", CACHE_PART))

    def test_padding_of_every_kind(self):
        for kind in ("text", "rodata", "data", "bss"):
            section = Section(f".{kind}.new.main", SHT_PROGBITS, SHF_ALLOC, 100, 4, bytes(100))
            marks = [Symbol(f"ARM9_{kind.upper()}_{end}", None, 0x1000) for end in ("START", "END")]
            program = SimpleNamespace(mods={"hens": ObjectFile(0, [section], [])})
            padding, = cache_padding(program, marks, ["main"]).sections
            self.assertEqual((padding.name, padding.size), (section.name, CACHE_PART - 100))

    def test_read_only_data_goes_to_a_place_that_is_there(self):
        contents = made(("names",), kind=".rodata")
        self.placed(contents)
        self.assertEqual(contents.sections[0].name, ".data.new.main")

    def test_a_constructor_is_an_error(self):
        with self.assertRaisesRegex(UserError, "variable with a constructor"):
            self.placed(made(("start",), kind=".ctor"))

    def test_too_much(self):
        program = self.placed(made(("lay", (), 100)))
        self.assertEqual(check_memory(program, 2048, 4096)[-1],
                         "The game has 2,048 bytes less memory to work with, of 4,096 that it can spare")
        with self.assertRaisesRegex(UserError, "hens: 100 bytes(.|\n)*1,024 bytes too much"):
            check_memory(program, 2048, 1024)

    def test_own_overlay(self):
        script = add_overlays("    OV009 : ORIGIN = 0 > ov009.bin\n"
                              "    SPACE : ORIGIN = AFTER(OV009)\n    .ov009 : {\n    } > OV009\n",
                              ["ov010", "ov011"], "ov009")
        self.assertIn("OV011 : ORIGIN = AFTER(OV010)", script)
        self.assertIn("SPACE : ORIGIN = AFTER(OV009, OV010, OV011)", script)
        self.assertLess(script.index("} > OV010"), script.index("*(.ctor.new.ov011)"))

    def test_block(self):
        script = add_block("MEMORY {\n    ARM9 : ORIGIN = 0x2000000 > arm9.bin\n    SPACE : ORIGIN = AFTER(ARM9)\n"
                           "    arena.MAIN : ORIGIN = AFTER(ARM9)\n}\nSECTIONS {\n    .arena.MAIN : {\n"
                           "    } > arena.MAIN\n}")
        self.assertIn("MOD : ORIGIN = AFTER(ARM9) > build/mod.bin\n", script)
        self.assertEqual(script.count("AFTER(ARM9, MOD)"), 2)
        self.assertLess(script.index("*(.text.new.mod)"), script.index("*(.bss.new.mod)"))
        self.assertLess(script.index("} > MOD"), script.index(".arena.MAIN : {"))


if __name__ == "__main__":
    unittest.main()
