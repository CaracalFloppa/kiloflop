"""What the comparison with the ROM says about a wrong build."""
from __future__ import annotations

import unittest
from pathlib import Path

from kiloflop.build.compare import ModuleComparison, readable, report
from kiloflop.build.rom import same_but_for_checksums
from kiloflop.formats.dsd import DelinkedFile, DsdSymbol, Module, Range

NOWHERE = Path("nowhere")


def compare(built: dict[str, tuple[int, int]], contents: bytes = bytes(24)) -> str:
    """Compare a module of two functions, `first` and `second`, with a build that has these addresses and sizes."""
    symbols = [DsdSymbol("first", 0x100, 8, True, False, "global"),
               DsdSymbol("second", 0x108, 16, True, False, "global")]
    files = [DelinkedFile("src/pair.cpp", True, (Range(".text", 0x100, 0x118),))]
    return report([ModuleComparison(
        Module("main", NOWHERE, NOWHERE, NOWHERE), contents, bytes(24),
        {name: {address: size} for name, (address, size) in built.items()}, symbols, files, 0x100)])


class CompareTest(unittest.TestCase):
    def test_a_grown_function_is_blamed_and_not_the_ones_it_moves(self):
        text = compare({"first": (0x100, 12), "second": (0x10C, 16)}, bytes(28))
        self.assertIn("first   src/pair.cpp", text)
        self.assertIn("8 bytes in the ROM, 12 in yours", text)
        self.assertNotIn("second", text)

    def test_functions_in_another_order(self):
        self.assertIn("is at 0x00000110 in yours", compare({"first": (0x110, 8), "second": (0x100, 16)}))

    def test_a_missing_function(self):
        text = compare({"second": (0x100, 16)}, bytes(16))
        self.assertIn("first", text)
        self.assertIn("the build has nothing of that name", text)

    def test_other_instructions_of_the_same_size(self):
        text = compare({"first": (0x100, 8), "second": (0x108, 16)}, bytes(12) + b"\1" + bytes(11))
        self.assertIn("second   src/pair.cpp", text)
        self.assertIn("has other contents, from 0x0000010c", text)

    def test_a_longer_module(self):
        text = compare({"first": (0x100, 8), "second": (0x108, 16)}, bytes(28))
        self.assertIn("It has 28 bytes, and the ROM's has 24.", text)

    def test_names_are_readable(self):
        self.assertEqual(readable("_ZN4Farm8next_dayEv"), "Farm::next_day")
        self.assertEqual(readable("_ZNK4FarmD1Ev"), "Farm::~Farm")
        self.assertEqual(readable("_Z9open_gatei"), "open_gate")
        self.assertEqual(readable("OS_Init"), "OS_Init")


class RomTest(unittest.TestCase):
    def test_only_the_checksums_may_differ(self):
        original = bytes(0x200)
        checksum, other = bytearray(original), bytearray(original)
        checksum[0x6C] = other[0x70] = 1
        self.assertTrue(same_but_for_checksums(checksum, original))
        self.assertFalse(same_but_for_checksums(other, original))
        self.assertFalse(same_but_for_checksums(original[:-1], original))


if __name__ == "__main__":
    unittest.main()
