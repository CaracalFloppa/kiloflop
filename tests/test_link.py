"""How objects are packed for the linker. No linker is needed."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from kiloflop.build.link import explain, pack
from kiloflop.formats.elf import (
    SHF_ALLOC,
    SHT_PROGBITS,
    Binding,
    ObjectFile,
    Relocation,
    Section,
    Symbol,
    write_object,
)


class PackTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def write(self, name: str, defines: str, uses: str = "", kind: str = ".text", binding: Binding = Binding.GLOBAL):
        section = Section(kind, SHT_PROGBITS, SHF_ALLOC, 4, 4, bytes(4))
        symbols = [Symbol(defines, section, binding=binding)]
        if uses:
            symbols.append(Symbol(uses, binding=Binding.GLOBAL))
            section.relocations = [Relocation(0, 2, symbols[-1], 0)]
        write_object(self.folder / name, [section], symbols, 0)

    def test_what_is_packed_and_what_stays_alone(self):
        self.write("hen.o", "lay", uses="feed")
        self.write("cow.o", "feed", uses="tick")
        self.write("start.o", "start", kind=".ctor")
        self.write("inline.o", "size", binding=Binding.WEAK)
        self.write("again.o", "lay")
        names = ["hen.o", "cow.o", "start.o", "inline.o", "again.o"]
        (self.folder / "objects.txt").write_text("".join(f"{name}\n" for name in names))
        (self.folder / "arm9.lcf").write_text("cow.o(.text)\nstart.o(.ctor)\nhen.o(.text)\n*(.data.new.main)\n")
        pack(self.folder, self.folder / "packs")

        self.assertEqual((self.folder / "packs/objects.txt").read_text().split(),
                         ["packs/0.o", "start.o", "inline.o", "again.o"])
        self.assertEqual((self.folder / "packs/arm9.lcf").read_text().split(),
                         ["0.o(.text.cow)", "start.o(.ctor)", "0.o(.text.hen)", "*(.data.new.main)"])
        packed = ObjectFile.read(self.folder / "packs/0.o")
        hen, cow = packed.sections
        self.assertIs(hen.relocations[0].symbol.section, cow)
        self.assertIsNone(cow.relocations[0].symbol.section)

    def test_a_source_without_what_delinks_txt_says_it_has(self):
        """The game links, and the comparison names what is missing."""
        write_object(self.folder / "hen.o", [], [], 0)
        (self.folder / "objects.txt").write_text("hen.o\n")
        (self.folder / "arm9.lcf").write_text("HEN = .;\nhen.o(.text)\n")
        pack(self.folder, self.folder / "packs")
        self.assertEqual((self.folder / "packs/arm9.lcf").read_text().split(), ["HEN", "=", ".;"])


class ExplainTest(unittest.TestCase):
    def test_what_is_missing(self):
        self.assertIn("No file defines feed.\n", explain('#   Undefined : "feed"', "Entry"))
        self.assertIn("symbols.txt has none of that name", explain('#   Undefined : "_start"', "_start"))


if __name__ == "__main__":
    unittest.main()
