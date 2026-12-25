"""What the fit step keeps, drops and renames, on small objects made by hand."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from kiloflop.build.fit import Fitter
from kiloflop.formats.elf import SHF_ALLOC, SHF_EXECUTE, SHT_PROGBITS, Binding, ObjectFile, Relocation, Section, Symbol

ABSOLUTE = 2                            # a relocation that puts in a full address
CODE = SHF_ALLOC | SHF_EXECUTE


def section(name: str, size: int, flags: int = SHF_ALLOC) -> Section:
    return Section(name, SHT_PROGBITS, flags, size, 4, bytes(size))


def function(name: str, *uses: Symbol, size: int = 8, binding: Binding = Binding.GLOBAL) -> Symbol:
    code = section(".text", size, CODE)
    code.relocations = [Relocation(0, ABSOLUTE, symbol, 0) for symbol in uses]
    return Symbol(name, code, size=size, binding=binding)


def data(name: str, size: int, binding: Binding = Binding.LOCAL) -> Symbol:
    return Symbol(name, section(".data", size), size=size, binding=binding)


def one_object(symbols: list[list], *ranges: tuple[str, int, int], path: str = "file.o") -> dict:
    return {"object": path, "module": "main", "symbols": symbols,
            "ranges": [{"kind": name, "linked_as": name, "start": start, "end": end} for name, start, end in ranges]}


class FitTest(unittest.TestCase):
    def fit(self, symbols: list[Symbol], *objects: dict, keep_new: bool = True,
            elsewhere: tuple[str, ...] = ()) -> list[ObjectFile]:
        compiled = ObjectFile(0, [symbol.section for symbol in symbols if symbol.section], symbols)
        plan = {"keep_new": keep_new, "startup_sections": [], "objects": list(objects)}
        with tempfile.TemporaryDirectory() as folder:
            Fitter("src/file.cpp", compiled, plan, set(elsewhere)).write(Path(folder))
            return [ObjectFile.read(Path(folder, part["object"])) for part in objects]

    def names(self, fitted: ObjectFile) -> list[str]:
        """What the object defines, in the order the linker will place it."""
        return [symbol.name for section in fitted.sections for symbol in fitted.symbols if symbol.section is section]

    def test_new_function_goes_after_the_one_before_it(self):
        [fitted] = self.fit([function("first"), function("new"), function("last")],
                            one_object([[0x100, "first", "global"], [0x108, "last", "global"]],
                                       (".text", 0x100, 0x110)))
        self.assertEqual(self.names(fitted), ["first", "new", "last"])

    def test_library_function_the_game_does_not_use_is_dropped(self):
        helper = function("helper", binding=Binding.LOCAL)
        [fitted] = self.fit([helper, function("used", helper), function("unused")],
                            one_object([[0x108, "used", "global"]], (".text", 0x100, 0x110)), keep_new=False)
        self.assertEqual(self.names(fitted), ["helper", "used"])

    def test_inline_function_kept_from_another_file_is_only_referred_to(self):
        inline = function("inline", binding=Binding.MULTIPLE)
        [fitted] = self.fit([inline, function("caller", inline)],
                            one_object([[0x100, "caller", "global"]], (".text", 0x100, 0x108)), elsewhere=("inline",))
        self.assertEqual(self.names(fitted), ["caller"])
        self.assertIsNone(fitted.sections[0].relocations[0].symbol.section)

    def test_string_takes_the_name_the_config_has_for_its_address(self):
        first, second = data("@12", 6), data("@13", 4)
        [fitted] = self.fit([function("user", first, second), first, second],
                            one_object([[0x100, "user", "global"], [0x208, "greeting", "local"]],
                                       (".text", 0x100, 0x108), (".data", 0x200, 0x20C)))
        self.assertEqual(self.names(fitted), ["user", "@12", "greeting"])

    def test_private_variable_used_from_two_objects_gets_a_name_both_know(self):
        counter = data("counter", 4)
        parts = [one_object([[0x100, "near", "global"], [0x200, "counter", "local"]], (".text", 0x100, 0x108),
                            (".data", 0x200, 0x204), path="near.o"),
                 one_object([[0x900, "far", "global"]], (".text", 0x900, 0x908), path="far.o")]
        near, far = self.fit([function("near", counter), function("far", counter), counter], *parts)
        self.assertEqual(self.names(near), ["near", "file$counter"])
        self.assertEqual([symbol.name for symbol in far.symbols if symbol.section is None], ["file$counter"])

    def test_copy_and_static_with_a_name_of_the_file_added(self):
        shared, static = function("shared", binding=Binding.MULTIPLE), function("update", binding=Binding.LOCAL)
        [fitted] = self.fit([shared, static],
                            one_object([[0x100, "shared@file", "weak"], [0x108, "file$update", "local"]],
                                       (".text", 0x100, 0x110)), elsewhere=("shared",))
        self.assertEqual(self.names(fitted), ["shared@file", "file$update"])

    def test_constructor_is_new_only_if_the_game_has_neither_version(self):
        [fitted] = self.fit([function("_ZN3HenC2Ev"), function("_ZN3HenC1Ev"), function("_ZN5ChickC1Ev")],
                            one_object([[0x100, "_ZN3HenC1Ev", "global"]], (".text", 0x100, 0x108)))
        self.assertEqual(self.names(fitted), ["_ZN3HenC1Ev", "_ZN5ChickC1Ev"])

    def test_second_version_of_a_constructor_is_a_label_of_the_first(self):
        second = function("_ZN1AC2Ev")
        [fitted] = self.fit([function("_ZN1AC1Ev"), second, function("caller", second)],
                            one_object([[0x100, "_ZN1AC1Ev", "global"], [0x100, "_ZN1AC2Ev", "label"],
                                        [0x108, "caller", "global"]], (".text", 0x100, 0x110)))
        self.assertEqual([section.size for section in fitted.sections if section.size], [8, 8])
        places = {symbol.name: (symbol.section, symbol.offset) for symbol in fitted.symbols}
        self.assertEqual(places["_ZN1AC2Ev"], places["_ZN1AC1Ev"])

    def test_function_the_config_has_elsewhere_stays_the_one_from_the_rom(self):
        named, by_address = function("_ZN3HenD0Ev"), function("func_02000200")
        [fitted] = self.fit([named, by_address, function("caller", named, by_address)],
                            one_object([[0x100, "caller", "global"]], (".text", 0x100, 0x108)),
                            elsewhere=("_ZN3HenD0Ev",))
        self.assertEqual(self.names(fitted), ["caller"])
        self.assertTrue(all(use.symbol.section is None for use in fitted.sections[0].relocations))

    def test_text_that_the_config_has_among_the_code_goes_there(self):
        version = Symbol("version", section(".version", 8), size=8, binding=Binding.LOCAL)
        first, second = self.fit([version, function("user", version)],
                                 one_object([[0x100, "version", "local"]], (".text", 0x100, 0x108), path="1.o"),
                                 one_object([[0x900, "user", "global"]], (".text", 0x900, 0x908), path="2.o"))
        self.assertEqual([part.name for part in first.sections], [".text"])
        self.assertEqual(self.names(first), ["file$version"])

    def test_first_data_of_a_file_goes_where_the_module_has_room(self):
        table = data("table", 4)
        [fitted] = self.fit([function("user", table), table],
                            one_object([[0x100, "user", "global"]], (".text", 0x100, 0x108)))
        self.assertEqual([part.name for part in fitted.sections], [".text", ".data.new.main"])

    def test_first_function_of_a_file_goes_where_the_module_has_room(self):
        for objects in ([[0x200, "table", "global"]], (".data", 0x200, 0x204)), ([],):
            [fitted] = self.fit([data("table", 4, Binding.GLOBAL), function("new")], one_object(*objects))
            self.assertIn(".text.new.main", [part.name for part in fitted.sections])


if __name__ == "__main__":
    unittest.main()
