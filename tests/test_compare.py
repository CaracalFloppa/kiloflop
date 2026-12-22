"""What the comparison with the ROM says about a wrong build."""
from __future__ import annotations

import unittest
from pathlib import Path

from kiloflop.build.compare import ModuleComparison, readable, report
from kiloflop.build.rom import crc16, fill_in_checksums
from kiloflop.formats.dsd import DelinkedFile, DsdSymbol, Module, Range

NOWHERE = Path("nowhere")


def compare(built: dict[str, tuple[int, int]], contents: bytes = bytes(24)) -> str:
    """Compare a module of two functions, `first` and `second`, with a build that has these addresses and sizes."""
    symbols = [DsdSymbol("first", 0x100, 8, True, False, "global"),
               DsdSymbol("second", 0x108, 16, True, False, "global")]
    files = [DelinkedFile("src/pair.cpp", True, (Range(".text", 0x100, 0x118),))]
    return report([ModuleComparison(
        Module("main", NOWHERE, NOWHERE, NOWHERE, NOWHERE), contents, bytes(24),
        {name: {address: size} for name, (address, size) in built.items()}, symbols, files, 0x100)])


class CompareTest(unittest.TestCase):
    def test_a_grown_function_is_blamed_and_not_the_ones_it_moves(self):
        text = compare({"first": (0x100, 12), "second": (0x10C, 16)}, bytes(28))
        self.assertIn("first   src/pair.cpp", text)
        self.assertIn("8 bytes in the ROM, 12 in yours", text)
        self.assertTrue(text.endswith("See it: kiloflop diff src/pair.cpp first"), text)
        self.assertNotIn("second", text)

    def test_functions_in_another_order(self):
        self.assertIn("is at 0x00000110 in yours", compare({"first": (0x110, 8), "second": (0x100, 16)}))

    def test_an_added_function_is_blamed_and_not_the_one_after_it(self):
        text = compare({"first": (0x100, 8), "added": (0x108, 4), "second": (0x10C, 16)}, bytes(28))
        self.assertIn("Before it comes added, which symbols.txt doesn't have", text)
        self.assertNotIn("kiloflop diff", text)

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
    def test_checksums(self):
        self.assertEqual(crc16(b"123456789"), 0x4B37)       # the published check value of this CRC
        original = bytearray(0x9000)
        original[0x6C:0x6E] = b"\x12\x34"
        original[0x15E:0x160] = crc16(original[:0x15E]).to_bytes(2, "little")

        rom = bytearray(0x9000)
        self.assertTrue(fill_in_checksums(rom, original))
        self.assertEqual(rom, original)

        changed = bytearray(0x9000)
        changed[0x4000] = 1
        self.assertFalse(fill_in_checksums(changed, original))
        self.assertEqual(changed[0x6C:0x6E], bytes(2))


if __name__ == "__main__":
    unittest.main()
