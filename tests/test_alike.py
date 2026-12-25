"""What makes two objects of the same code look the same to objdiff, and that other code still looks different."""
from __future__ import annotations

import struct
import unittest

from kiloflop.build.fit import Place, PlannedRange
from kiloflop.build.split import functions_apart
from kiloflop.editor.alike import ABSOLUTE, Names, filled_up, make_alike
from kiloflop.formats.elf import (
    SHF_ALLOC,
    SHF_EXECUTE,
    SHT_PROGBITS,
    ObjectFile,
    Relocation,
    Section,
    Symbol,
    SymbolKind,
)

CODE = SHF_ALLOC | SHF_EXECUTE
START, SIZE = 0x100, 0x10
PART = {"module": "main", "ranges": [{"start": START, "end": START + SIZE}]}
NAMES = Names({"function": {("main", START)}, "table": {("main", 0x200)}, "after_table": {("main", 0x210)},
               "overlay_table": {("ov001", 0x210)}}, frozenset({"STACK_SIZE"}))


def one_function(target: Symbol | None = None, addend: int = 0, word: int = 0) -> ObjectFile:
    """A function whose third word refers to `target`, or is a number."""
    code = Section(".text", SHT_PROGBITS, CODE, SIZE, 4, struct.pack("<4I", 1, 2, word, 4))
    if target:
        code.relocations = [Relocation(8, ABSOLUTE, target, addend)]
    symbols = [Symbol("function", code, size=SIZE, kind=SymbolKind.FUNCTION)]
    return ObjectFile(0, [code], symbols + ([target] if target else []))


class AlikeTest(unittest.TestCase):
    def reference(self, yours: ObjectFile, original: ObjectFile) -> tuple[str, int] | int:
        """What the third word of yours is after it was made alike: a name and what is added to it, or a number."""
        place = Place(PlannedRange("file.o", "main", ".text", ".text", START, START + SIZE), START)
        [section] = make_alike(yours, [place], original, PART, NAMES).sections
        if section.relocations:
            return section.relocations[0].symbol.name, section.relocations[0].addend
        return struct.unpack_from("<I", section.data, 8)[0]

    def test_another_name_for_the_same_address(self):
        yours, original = one_function(Symbol("table"), 0x10), one_function(Symbol("after_table"))
        self.assertEqual(self.reference(yours, original), ("after_table", 0))

    def test_another_address_stays_different(self):
        yours, original = one_function(Symbol("table"), 0xC), one_function(Symbol("after_table"))
        self.assertEqual(self.reference(yours, original), ("table", 0xC))

    def test_the_same_address_in_an_overlay_is_another(self):
        yours, original = one_function(Symbol("table"), 0x10), one_function(Symbol("overlay_table"))
        self.assertEqual(self.reference(yours, original), ("table", 0x10))

    def test_a_constant_of_the_linker_script_is_a_number_in_the_rom(self):
        self.assertEqual(self.reference(one_function(Symbol("STACK_SIZE")), one_function(word=0x400)), 0x400)

    def test_an_address_that_dsd_took_for_a_number(self):
        self.assertEqual(self.reference(one_function(Symbol("table"), 4), one_function(word=0x204)), 0x204)
        self.assertEqual(self.reference(one_function(Symbol("table"), 4), one_function(word=0x208)), ("table", 4))

    def test_zeros_after_the_last_string(self):
        def one_string(contents: bytes) -> ObjectFile:
            data = Section(".data", SHT_PROGBITS, SHF_ALLOC, len(contents), 4, contents)
            return ObjectFile(0, [data], [Symbol("string", data, size=len(contents), kind=SymbolKind.OBJECT)])

        original = one_string(b"weed\0\0\0\0")
        for yours, filled in ((b"weed\0", b"weed\0\0\0\0"),            # the linker does the same
                              (b"wee\0", b"wee\0"), (b"weeds\0", b"weeds\0\0\0")):  # these are other strings
            with self.subTest(yours):
                made = filled_up(one_string(yours), original)
                self.assertEqual((made.sections[0].data, made.symbols[0].size), (filled, len(filled)))
        self.assertEqual(filled_up(one_string(b"we"), one_string(b"wee\0")).sections[0].data, b"we")

    def test_each_function_gets_its_section(self):
        code = Section(".text", SHT_PROGBITS, CODE, 0x18, 4, bytes(range(0x18)))
        first = Symbol("first", code, size=0x10, kind=SymbolKind.FUNCTION)
        second = Symbol("second", code, 0x10, 8, SymbolKind.FUNCTION)
        code.relocations = [Relocation(4, ABSOLUTE, second, 0), Relocation(0x14, ABSOLUTE, first, 0)]
        apart = functions_apart(ObjectFile(0, [code], [first, second]))
        self.assertEqual([section.data for section in apart.sections], [bytes(range(0x10)), bytes(range(0x10, 0x18))])
        self.assertEqual([[each.offset for each in section.relocations] for section in apart.sections], [[4], [4]])
        self.assertEqual((second.section, second.offset), (apart.sections[1], 0))


if __name__ == "__main__":
    unittest.main()
