"""`kiloflop match` on a made-up game: 0x130 bytes of code and tables, and no compiler."""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import random
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from kiloflop import cli
from kiloflop.errors import UserError
from kiloflop.formats.dsd import Range
from kiloflop.formats.elf import Section, Symbol, SymbolKind
from kiloflop.game import Game
from kiloflop.matching.attempts import show_comparison, try_forms
from kiloflop.matching.claim import Claim, renamed, written
from kiloflop.matching.code import decode
from kiloflop.matching.definition import find_definition
from kiloflop.matching.forms import Form, Forms, first_form, search
from kiloflop.matching.layout import Layout
from kiloflop.matching.listing import listing
from kiloflop.matching.rom import Function, Rom, literal
from kiloflop.matching.score import exchanged, score
from kiloflop.matching.switch import Return, Switch, Writer, show_switch
from kiloflop.matching.tables import Finder, header_copies
from kiloflop.matching.trial import Trial, Wanted

START = 0x02000000
FEEDS, COW_FEEDS, TEXTS = START + 0x100, START + 0x118, START + 0x130
CODE = """
e3500000    hen_price:  cmp   r0, #0
0a000002                beq   14
e3500001                cmp   r0, #1
0a000009                beq   38
ea00000a                b     40
e3510000    14:         cmp   r1, #0
0a000002                beq   28
e3510001                cmp   r1, #1
0a000002                beq   30
ea000005                b     40
e3a00032    28:         mov   r0, #50
e12fff1e                bx    lr
e3a00050    30:         mov   r0, #80
e12fff1e                bx    lr
e3a00014    38:         mov   r0, #20
e12fff1e                bx    lr
e3e00000    40:         mvn   r0, #0
e12fff1e                bx    lr
e92d4010    hen_feed:   push  {r4, lr}
e1a04000                mov   r4, r0
eb000014                bl    count_hens
e59f1018                ldr   r1, =feeds
e0811184                add   r1, r1, r4, lsl #3
e1d100b0                ldrh  r0, [r1]
e5911004                ldr   r1, [r1, #4]
eb000011                bl    say
e1a00c04                lsl   r0, r4, #24
e1a00c40                asr   r0, r0, #24
e8bd8010                pop   {r4, pc}
02000100                .word feeds
e92d4010    cow_feed:   push  {r4, lr}
e1a04000                mov   r4, r0
eb000008                bl    count_hens
e59f1018                ldr   r1, =0x02000118
e0811184                add   r1, r1, r4, lsl #3
e1d100b0                ldrh  r0, [r1]
e5911004                ldr   r1, [r1, #4]
eb000005                bl    say
e1a00c04                lsl   r0, r4, #24
e1a00c40                asr   r0, r0, #24
e8bd8010                pop   {r4, pc}
02000118                .word 0x02000118
e3a00003    count_hens: mov   r0, #3
e12fff1e                bx    lr
e12fff1e    say:        bx    lr
"""
CONTENTS = b"".join(struct.pack("<I", int(line.split()[0], 16)) for line in CODE.strip().splitlines())
CONTENTS = CONTENTS.ljust(0x100, b"\0")
CONTENTS += struct.pack("<6I", 300, TEXTS, 25, TEXTS + 8, 10, TEXTS + 12) * 2
CONTENTS += b"Corn\n\0\0\0Hay\0A \"hen\"\0\0\0\0"
RELOCATIONS = [(0x50, "arm_call", 0xA8), (0x64, "arm_call", 0xB0), (0x74, "load", 0x100), (0x80, "arm_call", 0xA8),
               (0x94, "arm_call", 0xB0), (0xA4, "load", 0x118), (0xB4, "load", 0x104),
               *((table + 8 * row + 4, "load", text) for table in (0x100, 0x118)
                 for row, text in enumerate((0x130, 0x138, 0x13C)))]
FILES = {
    "kiloflop.toml": f"""
[game]
name = "farm"
title = "Farm"
rom = "roms/farm.nds"
rom_sha1 = "{hashlib.sha1(b'farm').hexdigest()}"
dsd_config = "farm/config/config.yaml"
[compile]
compiler = "2.0/sp1p5"
flags = []
[link]
linker = "2.0/sp1p5"
flags = []
irq_stack_size = 0
system_stack_size = 0
""",
    "farm/extract/config.yaml": "",
    "farm/config/config.yaml": "rom_config: ../extract/config.yaml\nmain_module:\n  name: main\n  object: main.bin\n"
                               "  delinks: delinks.txt\n  symbols: symbols.txt\n  relocations: relocs.txt\n"
                               "autoloads: []\noverlays: []\n",
    "farm/config/delinks.txt": """\
    .text start:0x02000000 end:0x02000100 kind:code align:4
    .rodata start:0x02000100 end:0x02000130 kind:rodata align:4
    .data start:0x02000130 end:0x02000150 kind:data align:4

src/cow.cpp:
    complete
    .text start:0x02000078 end:0x020000a8
""",
    "farm/config/symbols.txt": """\
_Z9hen_priceii kind:function(arm,size=0x48) addr:0x02000000
func_02000048 kind:function(arm,size=0x30) addr:0x02000048
cow_feed kind:function(arm,size=0x30) addr:0x02000078
count_hens kind:function(arm,size=0x8) addr:0x020000a8
say kind:function(arm,size=0x4) addr:0x020000b0
feeds kind:data(any) addr:0x02000100
data_02000104 kind:data(any) addr:0x02000104
""",
    "farm/config/relocs.txt": "".join(f"from:{START + place:#010x} kind:{kind} to:{START + target:#010x} module:main\n"
                                      for place, kind, target in RELOCATIONS),
    "src/hen.cpp": "int hen_feed(int hen);\n",
    "src/cow.cpp": "int cow_feed(int cow) { return cow; }\n",
    "include/kinds.hpp": "enum Kind { KIND_EGG, KIND_FEATHER, /* KIND_WOOL, */ };\n"
                         "enum { SMALL = 50, LARGE = 0x50 };\n",
}
needs_capstone = unittest.skipUnless(importlib.util.find_spec("capstone"), "pip install kiloflop[match]")


class RomCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()
        for path, text in FILES.items():
            self.write(path, text)
        (self.folder / "farm/extract/arm9").mkdir()
        (self.folder / "farm/extract/arm9/arm9.bin").write_bytes(CONTENTS)
        self.enterContext(contextlib.chdir(self.folder))

    def write(self, path: str, text: str) -> None:
        (self.folder / path).parent.mkdir(parents=True, exist_ok=True)
        (self.folder / path).write_text(text, encoding="utf-8", newline="\n")

    def rom(self) -> Rom:
        return Rom(Game.load(self.folder))

    def match(self, *arguments: str) -> str:
        """What `kiloflop match` prints."""
        printed = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="\n")
        with contextlib.redirect_stdout(printed), patch("sys.argv", ["kiloflop", "match", *arguments]):
            status = cli.main()
        printed.flush()
        text = printed.buffer.getvalue().decode("utf-8")
        self.assertFalse(status, text)
        return text


class ReadingTest(RomCase):
    def test_finding_a_function(self):
        rom = self.rom()
        for text in ("hen_price", "0x02000000", "0x2000000", "price", "main:0x02000000", "_Z9hen_priceii"):
            self.assertEqual(rom.find(text).address, START, text)
        with self.assertRaises(UserError):
            rom.find("goat")

    def test_what_refers_to_what(self):
        rom = self.rom()
        self.assertEqual(rom.users["main", START + 0xA8], {("main", START + 0x48), ("main", START + 0x78)})
        self.assertEqual(rom.data_users["main", FEEDS], {("main", START + 0x48)})
        self.assertTrue(rom.is_text(("main", TEXTS)))
        self.assertFalse(rom.is_text(("main", FEEDS)))
        self.assertEqual(rom.text(("main", TEXTS)), b"Corn\n")

    def test_a_name_for_a_declaration(self):
        rom = self.rom()
        rom.names |= {("main", TEXTS): "names$1042", ("main", TEXTS + 8): "@77"}
        for place, name in ((("main", FEEDS), "feeds"), (("main", TEXTS), "names"),
                            (("main", TEXTS + 8), "data_02000138"), (("ov002", FEEDS), "data_ov002_02000100")):
            self.assertEqual(rom.declared_name(place), name)

    def test_a_text_as_cpp(self):
        self.assertEqual(literal(b'A "hen"\n\\\x81\x40'), r'"A \"hen\"\n\\\201@"')

    @needs_capstone
    def test_show(self):
        shown = self.match("show", "0x02000048")
        self.assertIn("func_02000048   main:0x02000048, 48 bytes, in no source", shown)
        self.assertIn("ldr r1, =feeds;", shown)
        self.assertIn("bl count_hens;\n", shown)
        self.assertIn("r0 = s8 r4;", shown)
        self.assertNotIn(".word", shown)

    @needs_capstone
    def test_a_text_that_can_be_a_number(self):
        """`hen_price` reads the last word of .data, 82, as a number. The text there would be "R"."""
        rom = self.rom()
        code = bytearray(rom.contents["main"].ljust(0x150, b"\0"))
        struct.pack_into("<2I", code, 0, 0xE59F0008, 0xE5900000)        # ldr r0, =0x0200014c; ldr r0, [r0]
        struct.pack_into("<I", code, 0x14C, 82)
        (self.folder / "farm/extract/arm9/arm9.bin").write_bytes(code)
        self.write("farm/config/relocs.txt", FILES["farm/config/relocs.txt"]
                   + "from:0x02000010 kind:load to:0x0200014c module:main\n")
        self.assertIn("\ns32 data_0200014c = 82;\n", self.match("data", "hen_price"))
        self.assertIn('ldr r0, =data_02000104 + 72 "R";', self.match("show", "hen_price"))

    @needs_capstone
    def test_a_place_that_belongs_to_a_table(self):
        """relocs.txt gives it as the table and a distance. So it is no second table, and doesn't end the first."""
        self.write("farm/config/symbols.txt", re.sub("data_02000104.*\n", "", FILES["farm/config/symbols.txt"]))
        self.write("farm/config/relocs.txt", FILES["farm/config/relocs.txt"].replace(
            "to:0x02000104", "to:0x02000100 add:0x4"))
        rom = self.rom()
        self.assertEqual(rom.references["main", START + 0xB4], ("main", FEEDS + 4))
        self.assertEqual(rom.next_mark(("main", FEEDS)), COW_FEEDS)

    @needs_capstone
    def test_an_address_in_a_table_is_no_second_table(self):
        self.write("farm/config/delinks.txt", FILES["farm/config/delinks.txt"].partition("src/")[0])
        self.write("farm/config/relocs.txt", FILES["farm/config/relocs.txt"].replace(
            "from:0x020000b4", "from:0x02000068"))      # it has the address of the table's second member, too
        self.assertRegex(self.match("list"), r"func_02000048   needs 1 table, 2 of the 2 functions it calls\n")

    @needs_capstone
    def test_near(self):
        shown = self.match("near", "0x02000048")
        self.assertIn("cow_feed   0x02000078, src/cow.cpp", shown)
        self.assertRegex(shown, r"feeds +data_02000104 \+ 20\n")
        self.assertNotIn("count_hens", shown)           # both call it

    @needs_capstone
    def test_list(self):
        shown = self.match("list")
        self.assertIn("4 functions without a source", shown)
        self.assertRegex(shown, r"0x02000048 +48  func_02000048   as cow_feed in src/cow.cpp")
        self.assertNotRegex(shown, r"0x02000078 +48")
        self.assertIn("func_02000048", self.match("list", "src/cow.cpp"))


@needs_capstone
class SwitchTest(RomCase):
    def test_nested_and_with_names(self):
        shown = self.match("switch", "hen_price", "--names", "a0=include/kinds.hpp", "--names",
                           "result=include/kinds.hpp")
        self.assertEqual(shown, """\
int hen_price(int a0, int a1)
{
    switch (a0) {
    case KIND_EGG:
        switch (a1) {
        case 0:
            return SMALL;
        case 1:
            return LARGE;
        }
        break;
    case KIND_FEATHER:
        return 20;
    }
    return -1;
}
""")

    def test_long_stretches_of_numbers(self):
        """The longest one is what comes behind the `if`. One can go from the positive numbers on to the negative."""
        for start, end, test in ((100, 1000, "100 <= a0 && a0 <= 999"), (1 << 31, 3 << 30, "a0 <= -1073741825"),
                                 (0x7FFFFF00, 0x80000100, "0x7fffff00 <= static_cast<unsigned>(a0) && "
                                                          "static_cast<unsigned>(a0) < 0x80000100"),
                                 (0x7FFFFF00, 1 << 32, "static_cast<unsigned>(a0) >= 0x7fffff00")):
            rest = ((0, 1 << 32),)                      # as long as it has to be
            tree = Switch(0, 0, "r0", (((((start, end)),), Return(0, 0, 1)), (rest, Return(4, 4, 2))))
            self.assertEqual(list(Writer({}).lines(tree)),
                             [f"    if ({test}) {{", "        return 1;", "    }", "    return 2;"])

    def test_another_function(self):
        with self.assertRaisesRegex(UserError, "it calls another function"):
            rom = self.rom()
            show_switch(rom, rom.find("cow_feed"), {})

    def test_one_that_calculates(self):
        """It ends, though each pair of numbers gives another result."""
        rom = self.rom()
        add = bytes.fromhex("010080e01eff2fe1")                     # add r0, r0, r1; bx lr
        rom.contents["main"] = add + rom.contents["main"][len(add):]
        with self.assertRaisesRegex(UserError, "calculates"):
            show_switch(rom, rom.find("hen_price"), {})


@needs_capstone
class DataTest(RomCase):
    def test_a_table_with_texts(self):
        shown = self.match("data", "0x02000048")
        self.assertIn("struct Entry1 {\n    u16 unk_0;\n    u16 unk_2;\n    const char *unk_4;\n};", shown)
        self.assertIn('const Entry1 feeds[3] = {\n    {300, 0, "Corn\\n"},\n    {25, 0, "Hay"},\n'
                      '    {10, 0, "A \\"hen\\""},\n};', shown)
        self.assertIn("feeds: nothing is seen to read +0x2", shown)
        self.assertIn("//     .rodata start:0x02000100 end:0x02000118", shown)

    def test_data_that_is_partly_in_the_source(self):
        """Only the rest of it is new."""
        self.write("farm/config/delinks.txt", FILES["farm/config/delinks.txt"]
                   + "\nsrc/hen.cpp:\n    complete\n    .data start:0x02000138 end:0x0200013c\n")
        rom = self.rom()
        found = Finder(rom).find([rom.find("0x02000048")])
        self.assertEqual(found.free_ranges(rom, "main", "src/hen.cpp"),
                         [Range(".rodata", FEEDS, COW_FEEDS), Range(".data", TEXTS, TEXTS + 8),
                          Range(".data", TEXTS + 12, TEXTS + 20)])

    def test_a_short_text_with_other_letters(self):
        """By itself it could be a number. Among texts it is one."""
        contents = CONTENTS.replace(b"Hay\0", b"\xC9t\xE9\0")
        (self.folder / "farm/extract/arm9/arm9.bin").write_bytes(contents)
        self.assertFalse(self.rom().is_text(("main", TEXTS + 8)))
        shown = self.match("data", "0x02000048")
        self.assertIn('{25, 0, "\\311t\\351"},', shown)
        self.assertNotIn("holds addresses", shown)

    def test_constants_of_a_header(self):
        """The second table starts like the header's constants, so it is taken for a copy of them."""
        self.write("kiloflop.toml", FILES["kiloflop.toml"]
                   + f'[[match.header_data]]\nheader = "feeds.hpp"\nwords = [300, {TEXTS:#x}, 25]\n')
        found = Finder(self.rom()).find([self.rom().find("cow_feed")])
        self.assertEqual([(copy.header, copy.start) for copy in found.headers], [("feeds.hpp", COW_FEEDS)])
        self.assertEqual(found.tables, [])

    def test_words_that_are_none(self):
        for words, message in (("[-1]", "from 0 to 0xffffffff"), ("[0x100000000]", "from 0 to 0xffffffff"),
                               ('["a"]', "is not a list of numbers"), ("3", "is not a list of numbers")):
            self.write("kiloflop.toml", FILES["kiloflop.toml"]
                       + f'[[match.header_data]]\nheader = "feeds.hpp"\nwords = {words}\n')
            with self.assertRaisesRegex(UserError, message):
                Finder(self.rom())

    def test_a_copy_starts_at_a_whole_word(self):
        """The same bytes one place further on are no copy, and don't hide one that comes after them."""
        self.write("kiloflop.toml", FILES["kiloflop.toml"]
                   + '[[match.header_data]]\nheader = "feeds.hpp"\nwords = [0x01010101]\n')
        rom = self.rom()
        rom.contents["main"] = bytes([0, 1, 1, 1, 1, 1, 1, 1])
        self.assertEqual([copy.start for copy in header_copies(rom)], [START + 4])


class OverlayCase(RomCase):
    """The same game with two overlays that take turns at one place. `pick_egg` in ov002 reads `feeds`, which is in the
    main program, and a table of its own. The function in ov003 reaches over the address at which `pick_egg` starts."""
    PICK, EGGS = 0x02000200, 0x02000218

    def setUp(self):
        super().setUp()
        entries = ""
        for name, contents, delinks, symbols, references in (
                ("ov002", struct.pack("<8I", 0xE59F1008, 0xE59F0008, 0xE5900000, 0xE12FFF1E, FEEDS, self.EGGS, 5, 6),
                 "    .text start:0x02000200 end:0x02000218\n    .rodata.eggs start:0x02000218 end:0x02000220\n",
                 "pick_egg kind:function(arm,size=0x18) addr:0x02000200\neggs kind:data(any) addr:0x02000218\n",
                 "from:0x02000210 kind:load to:0x02000100 module:main\n"
                 "from:0x02000214 kind:load to:0x02000218 module:overlay(2)\n"),
                ("ov003", struct.pack("<8I", *[0xE1A00000] * 7, 0xE12FFF1E),
                 "    .text start:0x020001f8 end:0x02000218\n",
                 "wait kind:function(arm,size=0x20) addr:0x020001f8\n", "")):
            for file, text in (("delinks", delinks), ("symbols", symbols), ("relocs", references)):
                self.write(f"farm/config/{name}/{file}.txt", text)
            (self.folder / "farm/extract/arm9_overlays").mkdir(exist_ok=True)
            (self.folder / f"farm/extract/arm9_overlays/{name}.bin").write_bytes(contents)
            entries += (f"  - id: {int(name[2:])}\n    name: {name}\n    object: {name}.bin\n"
                        f"    delinks: {name}/delinks.txt\n    symbols: {name}/symbols.txt\n"
                        f"    relocations: {name}/relocs.txt\n")
        self.write("farm/config/config.yaml",
                   FILES["farm/config/config.yaml"].replace("overlays: []\n", f"overlays:\n{entries}"))


@needs_capstone
class OverlayTest(OverlayCase):
    def test_the_last_thing_of_a_module(self):
        """It goes on to the end of its section."""
        self.assertEqual(self.rom().next_mark(("ov002", self.EGGS)), self.EGGS + 8)

    def test_data_of_another_module(self):
        """A source in an overlay can't have the main program's data."""
        shown = self.match("data", "pick_egg")
        self.assertIn("//   feeds, in main, another module\n", shown)
        self.assertNotIn("0x02000100", shown)
        rom = self.rom()
        found = Finder(rom).find([rom.find("pick_egg")])
        self.assertEqual([table.start for table in found.tables], [self.EGGS])
        self.assertEqual(found.free_ranges(rom, "ov002", "src/egg.cpp"),
                         [Range(".rodata.eggs", self.EGGS, self.EGGS + 8)])

    def test_an_address_in_two_overlays(self):
        """The function that starts there is meant, and not the one that only reaches over it."""
        rom = self.rom()
        self.assertEqual(rom.find("0x02000200").name, "pick_egg")
        self.assertEqual(rom.find("ov003:0x02000200").name, "wait")
        with self.assertRaisesRegex(UserError, "2 functions"):
            rom.find("0x02000204")
        self.assertEqual(rom.find("pick_egg").typed, "ov002:0x02000200")

    def test_a_section_with_a_longer_name(self):
        rom = self.rom()
        function = rom.find("pick_egg")
        new = Claim(rom, "src/egg.cpp", rom.modules["ov002"], {function.address: "pick_egg"}, [function])
        new.find_data()
        delinks = new.texts(with_data=True)[rom.modules["ov002"].delinks]
        self.assertIn("src/egg.cpp:\n    complete\n    .text start:0x02000200 end:0x02000218\n"
                      "    .rodata.eggs start:0x02000218 end:0x02000220\n", delinks)


class ClaimTest(RomCase):
    def layout(self, *vtables: int) -> Layout:
        return Layout((self.folder / "farm/config/delinks.txt").read_text(encoding="utf-8"), frozenset(vtables))

    def own_lines(self, layout: Layout) -> str:
        return layout.text.partition("src/cow.cpp:")[2]

    def test_a_function_that_does_not_match_yet(self):
        layout, area = self.layout(), (".text", START + 0x48, START + 0x78)
        layout.begin("src/cow.cpp", *area)
        layout.begin("src/cow.cpp", *area)              # a second time changes nothing
        self.assertEqual(layout.text, FILES["farm/config/delinks.txt"].replace(
            "src/cow.cpp:", "src/cow@02000048.cpp:\n    .text start:0x02000048 end:0x02000078\n\nsrc/cow.cpp:"))
        layout.add("src/cow.cpp", *area)
        self.assertEqual(layout.text, FILES["farm/config/delinks.txt"].replace("0x02000078", "0x02000048"))

    def test_a_part_of_what_does_not_match_yet(self):
        """The rest of its range stays, before it and behind it, and each entry has a name of its own."""
        layout = self.layout()
        layout.begin("src/hen.cpp", ".rodata", FEEDS, START + 0x130)
        layout.add("src/hen.cpp", ".rodata", FEEDS + 8, FEEDS + 16)
        layout.add("src/hen.cpp", ".rodata", FEEDS, FEEDS + 4)
        entries = {entry.path: (entry.is_complete, entry.ranges[".rodata"]) for entry in layout.entries[1:]}
        self.assertEqual(entries, {
            "src/hen@02000100.cpp": (True, (FEEDS, FEEDS + 4)),
            "src/hen@02000104.cpp": (False, (FEEDS + 4, FEEDS + 8)),
            "src/hen.cpp": (True, (FEEDS + 8, FEEDS + 16)),
            "src/hen@02000110.cpp": (False, (FEEDS + 16, START + 0x130))})

    def test_the_order_of_data_that_is_partly_begun(self):
        layout = self.layout()
        layout.begin("src/cow.cpp", ".rodata", FEEDS, FEEDS + 8)
        layout.add("src/cow.cpp", ".rodata", FEEDS + 8, FEEDS + 16)
        self.assertEqual([entry.path for entry in layout.entries if ".rodata" in entry.ranges],
                         ["src/cow@02000100.cpp", "src/cow@02000108.cpp"])

    def test_pieces_that_do_not_touch(self):
        layout = self.layout()
        layout.add("src/hen.cpp", ".text", START, START + 0x48)
        layout.add("src/hen.cpp", ".text", START + 0xA8, START + 0xB0)
        self.assertIn("src/hen@020000a8.cpp:\n    complete\n    .text start:0x020000a8 end:0x020000b0\n", layout.text)
        layout.add("src/hen.cpp", ".text", START + 0x48, START + 0xA8)      # fills the gap
        self.assertNotIn("@", layout.text)
        self.assertIn("src/hen.cpp:\n    complete\n    .text start:0x02000000 end:0x020000b0\n", layout.text)

    def test_sections_stand_in_their_order(self):
        layout = self.layout()
        layout.add("src/cow.cpp", ".data", TEXTS, TEXTS + 8)
        layout.add("src/cow.cpp", ".rodata", FEEDS, COW_FEEDS)
        self.assertEqual(re.findall(r"^    (\.\w+) .*$", self.own_lines(layout), re.M), [".text", ".rodata", ".data"])

    def test_entries_stand_in_the_order_of_their_data(self):
        layout = self.layout()
        for start in (TEXTS + 0x18, TEXTS, TEXTS + 0xC):
            layout.add("src/cow.cpp", ".data", start, start + 8)
        starts = re.findall(r"\.data start:0x(\w+)", layout.text.partition("\n\n")[2])
        self.assertEqual(starts, ["02000130", "0200013c", "02000148"])

    def test_texts_behind_vtables(self):
        """Usually they are one piece. For a compiler that writes the texts first, they are two."""
        for texts_first, starts in ((False, ["02000130"]), (True, ["02000140", "02000130"])):
            layout = self.layout(TEXTS)
            layout.add("src/cow.cpp", ".data", TEXTS, TEXTS + 0x10)
            layout.add("src/cow.cpp", ".data", TEXTS + 0x10, TEXTS + 0x20, texts_first)
            self.assertEqual(re.findall(r"\.data start:0x(\w+)", layout.text.partition("\n\n")[2]), starts)

    def test_what_else_an_entry_says(self):
        text = FILES["farm/config/delinks.txt"].replace("    complete\n", "    complete\n    something\n")
        self.assertEqual(Layout(text).text, text)

    @needs_capstone
    def test_names_for_what_was_claimed(self):
        rom = self.rom()
        found = Finder(rom).find([rom.find("0x02000048")])
        texts = renamed(rom, rom.modules["main"], {START + 0x48: "_Z8hen_feedi"}, [FEEDS, COW_FEEDS], found.tables)
        with written(texts) as keep:
            keep()
        symbols = (self.folder / "farm/config/symbols.txt").read_text(encoding="utf-8")
        self.assertIn("_Z8hen_feedi kind:function(arm,size=0x30) addr:0x02000048", symbols)
        self.assertIn("feeds kind:data(any) addr:0x02000100", symbols)
        self.assertIn("data_02000118 kind:data(any) addr:0x02000118", symbols)
        self.assertNotIn("data_02000104", symbols)      # inside the table
        relocations = (self.folder / "farm/config/relocs.txt").read_text(encoding="utf-8")
        self.assertIn("from:0x020000b4 kind:load to:0x02000100 add:0x4 module:main\n", relocations)
        self.assertEqual(self.rom().references["main", START + 0xB4], ("main", FEEDS + 4))

    @needs_capstone
    def test_the_whole_command(self):
        """With a compiler that gives the ROM's instructions or doesn't, and a source that then matches or doesn't."""
        same = {"instructions": [{"instruction": {"formatted": "bx lr"}}]}
        other = {"instructions": [{"instruction": {"formatted": "bx r1"}, "diff_kind": "DIFF_ARG_MISMATCH"}]}
        delinks = self.folder / "farm/config/delinks.txt"

        def claim(yours: dict, *problems: str | None) -> str:
            with (patch("kiloflop.matching.claim.prepared") as prepared,
                  patch("kiloflop.matching.claim.compared", side_effect=problems)):
                trial = prepared.return_value.__enter__.return_value
                trial.pair.return_value, trial.compiled_name = (same, yours), "_Z8hen_feedi"
                return self.match("claim", "src/hen.cpp", "hen_feed=0x02000048", "hen_feed=0x02000048")

        self.assertIn("1 registers", claim(other))
        self.assertEqual(self.rom().find("hen_feed").source, "src/hen.cpp")
        self.assertTrue(self.rom().find("hen_feed").is_open)

        before = delinks.read_text(encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "1 of 2 functions match"):
            claim(same, "1 of 2 functions match", "still", "still")
        self.assertEqual(delinks.read_text(encoding="utf-8"), before)

        self.assertIn("with 0x02000100 to 0x02000118 in .rodata", claim(same, None))
        self.assertFalse(self.rom().find("hen_feed").is_open)
        self.assertIn("""src/hen.cpp:
    complete
    .text start:0x02000048 end:0x02000078
    .rodata start:0x02000100 end:0x02000118
    .data start:0x02000130 end:0x02000144
""", delinks.read_text(encoding="utf-8"))

    def test_an_interrupted_claim(self):
        """The old config comes back, byte for byte."""
        path = self.folder / "farm/config/delinks.txt"
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        before = path.read_bytes()
        with self.assertRaises(KeyboardInterrupt), written({path: "half of it"}):
            self.assertEqual(path.read_bytes(), b"half of it")
            raise KeyboardInterrupt
        self.assertEqual(path.read_bytes(), before)

    @needs_capstone
    def test_names_that_are_gone(self):
        """Of the function, and of a place in its table, wherever the game has its sources."""
        subprocess.run(["git", "init", "--quiet"], check=True)
        self.write("code/barn.cpp", "extern int data_02000104;\n")
        self.write("code/yard.cpp", "void yard() { func_02000048(); }\n")
        same = {"instructions": [{"instruction": {"formatted": "bx lr"}}]}
        with (patch("kiloflop.matching.claim.prepared") as prepared,
              patch("kiloflop.matching.claim.compared", return_value=None)):
            trial = prepared.return_value.__enter__.return_value
            trial.pair.return_value, trial.compiled_name = (same, same), "_Z8hen_feedi"
            printed = self.match("claim", "src/hen.cpp", "hen_feed=0x02000048")
        self.assertIn("  data_02000104   code/barn.cpp\n  func_02000048   code/yard.cpp\n", printed)

    @needs_capstone
    def test_data_that_the_source_only_declares(self):
        same = {"instructions": [{"instruction": {"formatted": "bx lr"}}]}
        with (patch("kiloflop.matching.claim.prepared") as prepared,
              patch("kiloflop.matching.claim.compared", side_effect=("no data", "no data", None))):
            trial = prepared.return_value.__enter__.return_value
            trial.pair.return_value, trial.compiled_name = (same, same), "_Z8hen_feedi"
            self.assertIn("stays the ROM's", self.match("claim", "src/hen.cpp", "hen_feed=0x02000048"))
        self.assertIsNone(self.rom().data_source(("main", FEEDS)))


class TrialTest(unittest.TestCase):
    def trial(self, **parts: object) -> Trial:
        """One without a ROM: what it needs for a test is in `parts`."""
        trial = Trial.__new__(Trial)
        trial.source = "src/hen.cpp"
        vars(trial).update(parts)
        return trial

    def test_what_the_compiler_says(self):
        """Its errors don't say that they are errors, and only the last line has the word."""
        printed = ("build\\tmp1\\hen.cpp:3: warning: possible unwanted assignment\n"
                   "build\\tmp1\\hen.cpp:4: undefined identifier 'egg'\n"
                   "mwccarm.exe: ### Error: Compilation aborted at end of file ###")
        trial = self.trial(one=Mock(compile=Mock(side_effect=UserError(printed))))
        with self.assertRaises(UserError) as caught:
            trial.compile(Path("build/tmp1/hen.cpp").absolute(), Path("hen.o"))     # it prints another path
        self.assertIn("src/hen.cpp:4: undefined identifier 'egg'", str(caught.exception))
        self.assertNotIn("warning", str(caught.exception))
        self.assertNotIn("tmp1", str(caught.exception))

    def test_which_function_of_the_source(self):
        section = Section(".text", 1, 6, 4, 4)
        yours = Mock(symbols=[Symbol(name, section=section, kind=SymbolKind.FUNCTION)
                              for name in ("$a", "_ZN3Hen3layEv", "_ZN3Hen3layEi", "_ZN3Hen4feedEv")])
        function = Function("ov002", 0x02123456, 8, "func_ov002_02123456", False, None, True)
        for name, found in (("Hen::feed", "_ZN3Hen4feedEv"), ("_ZN3Hen3layEi", "_ZN3Hen3layEi")):
            trial = self.trial(wanted=Wanted(function, name), one=Mock(addresses={}))
            self.assertEqual(trial.your_function(yours).name, found)
        for name, problem in (("Hen::lay", "2 functions with the name Hen::lay.*\\n  _ZN3Hen3layEv=ov002:0x02123456"),
                              ("Hen::sit", "no function Hen::sit.\\n.*in it:\\n  Hen::lay\\n  Hen::feed\\n"
                                           "Say .*=ov002:0x02123456")):
            trial = self.trial(wanted=Wanted(function, name), one=Mock(addresses={}))
            with self.assertRaisesRegex(UserError, problem):
                trial.your_function(yours)


@needs_capstone
class ThumbTest(RomCase):
    def test_a_switch(self):
        """`add pc, r0` is followed by a table of distances, and here by the `default` in front of the cases."""
        rows = (4, 8)                                   # from the table's second row to `movs r0, #1`, and to #2
        for before, texts in (((0x2801,), ["cmp r0, #1"]),
                              ((0x2806, 0x3805), ["cmp r0, #6", "subs r0, #5"])):      # case 5 and case 6
            code = struct.pack(f"<{len(before)}H", *before) + struct.pack(
                "<2H2h5H", 0x0040, 0x4487, *rows, 0x4770, 0x2001, 0x4770, 0x2002, 0x4770)
            steps = decode(code, START, is_thumb=True)
            self.assertEqual([step.text for step in steps], [
                *texts, "lsls r0, r0, #1", "add pc, r0", "bx lr", "movs r0, #1", "bx lr", "movs r0, #2", "bx lr"])
            self.assertEqual(steps[len(texts) + 1].cases, (steps[-4].address, steps[-2].address))
        rom = self.rom()
        rom.contents["main"] = code + rom.contents["main"][len(code):]
        shown = listing(rom, Function("main", START, len(code), "pick", True, None, True))
        self.assertIn("add pc, r0 to e, 12; bx lr;\n\n    e: movs r0, 1; bx lr;\n\n   12: movs r0, 2; bx lr;", shown)


class ScoreTest(unittest.TestCase):
    def pair(self, *rows: tuple[str, str]) -> tuple[dict, dict]:
        def side(index: int) -> dict:
            return {"instructions": [{**({"instruction": {"formatted": row[index]}} if row[index] else {}),
                                      **({"diff_kind": "DIFF"} if row[0] != row[1] else {})} for row in rows]}
        return side(0), side(1)

    def test_kinds(self):
        for original, yours, kind in (("mov r0, #0x1", "mov r0, #0x2", "numbers"),
                                      ("mov r4, r0", "mov r5, r0", "registers"),
                                      ("ldr r0, [sp, #0x4]", "ldr r0, [sp, #0x8]", "stack"),
                                      ("bl hen", "bl cow", "names"),
                                      ("mov r0, #0x1", "add r0, r0, #0x1", "instructions"),
                                      ("bx lr", "", "instructions")):
            self.assertEqual(str(score(*self.pair((original, yours)))), f"1 {kind}")
        self.assertEqual(str(score(*self.pair(("bx lr", "bx lr")))), "matches")

    def test_another_order(self):
        pair = self.pair(("mov r0, #0x1", ""), ("mov r1, #0x2", "mov r1, #0x2"), ("", "mov r0, #0x1"))
        self.assertEqual(str(score(*pair)), "2 order")

    def test_the_nearer_one(self):
        registers, instructions = (score(*self.pair(row)) for row in (("mov r4, r0", "mov r5, r0"), ("bx lr", "")))
        self.assertLess(registers.order, instructions.order)

    def test_exchanged_registers(self):
        pair = self.pair(("mov r4, r0", "mov r5, r0"), ("add r4, r4, r1", "add r5, r5, r1"))
        self.assertEqual(exchanged(*pair), [("r4", "r5", 3)])


class FormsTest(unittest.TestCase):
    TEXT = """void Hen::lay(int count)
{
    int i;

    Nest *nest = this->nest;
    s32 eggs = count * 2;
    for (i = 0; i < eggs; i++)
        nest->add(count * i);
}"""

    def test_choices(self):
        forms = Forms("@type{int@|short@} hen(@type{int@|short@} a) { @{return a;@|@{a++;@|a--;@} return a;@} }")
        written = {forms.write(form) for form in forms.all()}
        self.assertEqual(forms.count, 8)
        self.assertEqual(forms.write(forms.first), "int hen(int a) { return a; }")
        self.assertIn("short hen(short a) { a--; return a; }", written)
        self.assertFalse([text for text in written if "int" in text and "short" in text])

    def test_a_choice_inside_another(self):
        """It counts only where it is in the text."""
        forms = Forms("@a{x@|y@b{1@|2@|3@}@}")
        self.assertEqual([forms.write(form) for form in forms.all()], ["x", "y1", "y2", "y3"])
        chance, seen = random.Random(3), set()
        for _ in range(200):
            seen.add(forms.neighbor(forms.first, chance))
        self.assertLessEqual(seen, set(forms.all()))

    def test_choices_that_are_wrong(self):
        for text, problem in (("@{a", "no @}"), ("a @| b", "Line 1"), ("@a{1@|2@} @a{1@}", "number of options")):
            with self.assertRaisesRegex(UserError, problem):
                Forms(text)

    def test_locals(self):
        forms = Forms(self.TEXT, True)
        self.assertEqual([each.name for each in forms.locals], ["i", "nest", "eggs"])
        self.assertEqual(forms.count, 1 + 2 * 2 + 6)
        self.assertEqual(len({forms.write(form) for form in forms.all()}), forms.count)
        self.assertEqual(forms.write(forms.first), self.TEXT)
        moved = forms.write(Form((), (1, 0)))
        self.assertIn("{\n    Nest *nest;\n    int i;\n\n    nest = this->nest;\n    s32 eggs = count * 2;\n", moved)

    def test_a_name_in_two_blocks_stays(self):
        text = "void f()\n{\n    int a = 1;\n    if (a) {\n        int b = 1;\n    }\n    int b = 2;\n}"
        self.assertEqual([each.name for each in Forms(text, True).locals], ["a"])

    def test_the_search_goes_on_from_the_best(self):
        """Five choices of six, of which one form is right. Each wrong pick costs one."""
        forms, tried = Forms("".join(f"@{{{'@|'.join('012345')}@}}" for _ in range(5))), 0
        for group, results in search(forms, 600, 16):
            for form in group:
                results[form] = (sum(pick != 4 for pick in form.picks),)
            tried += len(group)
            if min(results.values()) == (0,):
                break
        self.assertEqual(min(results.values()), (0,))
        self.assertLess(tried, 600)
        self.assertEqual(forms.count, 6 ** 5)

    def test_a_neighbor_is_a_form(self):
        forms, chance = Forms(self.TEXT, True), random.Random(3)
        everything, form = set(forms.all()), forms.first
        for _ in range(200):
            form = forms.neighbor(form, chance)
            self.assertIn(form, everything)


class DefinitionTest(unittest.TestCase):
    TEXT = """#include "hen.hpp"
int feed(int a);
// int feed(int a) { }
static int feed(int a)
{
    if (a) { return feed("}"[0]); }
    return 0;
}
Hen::Hen(int a) : Animal(a), nest(NULL)
{
}
int Hen::feed() const { return ::feed(1); }
"""

    def test_where_it_stands(self):
        for name, first, last in (("Hen::Hen", "Hen::Hen(int a) : Animal", "{\n}"),
                                  ("Hen::feed", "int Hen::feed() const", "::feed(1); }")):
            place = find_definition(self.TEXT, name)
            self.assertTrue(self.TEXT[place.start:].startswith(first), name)
            self.assertTrue(self.TEXT[:place.end].endswith(last), name)
        place = find_definition(self.TEXT.replace("int Hen::feed", "int Hen::eat"), "feed")
        self.assertTrue(self.TEXT[place.start:].startswith("static int feed(int a)\n{"))
        self.assertTrue(self.TEXT[:place.end].endswith("return 0;\n}"))

    def test_what_is_no_file(self):
        with tempfile.TemporaryDirectory() as folder:
            game = Mock(root=Path(folder), path_inside=lambda path: path.as_posix())
            with self.assertRaisesRegex(UserError, "There is no src/goat.cpp"):
                show_comparison(game, Path("src/goat.cpp"), "goat")
            with self.assertRaisesRegex(UserError, "There is no .*forms.cpp"):
                try_forms(game, Path("src/goat.cpp"), "goat", Path(folder, "forms.cpp"), False, 1, 1, False)

    def test_two_with_one_name(self):
        text = "int f(int a) { return a; }\nint f(int a, int b)\n{\n    return b;\n}\n"
        with self.assertRaisesRegex(UserError, "2 functions with the name f"):
            find_definition(text, "f")
        place = find_definition(text, "f", first_form("@{int@|short@} f(int a,\n      int b) { return a + b; }"))
        self.assertEqual(text[place.start:place.end], "int f(int a, int b)\n{\n    return b;\n}")

    def test_what_is_not_there(self):
        with self.assertRaisesRegex(UserError, "no function cow"):
            find_definition(self.TEXT, "cow")


class OutputTest(unittest.TestCase):
    def test_a_reader_that_has_enough(self):
        """`kiloflop match list | head` ends without a stack trace."""
        program = ("import sys; from unittest.mock import Mock; from kiloflop import cli; cli.Game = Mock(); "
                   "cli.show_diff = lambda *_: [print('x' * 100) for _ in range(9999)]; "
                   "sys.argv = ['kiloflop', 'diff']; cli.main()")
        with subprocess.Popen([sys.executable, "-c", program], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            process.stdout.read(10)
            process.stdout.close()
            self.assertEqual(process.stderr.read(), b"")
        self.assertEqual(process.returncode, 1)


class WantedTest(RomCase):
    def test_a_name_for_a_function_without_one(self):
        rom = self.rom()
        wanted = Wanted.parse(rom, "Hen::feed=0x02000048")
        self.assertEqual((wanted.name, wanted.function.address), ("Hen::feed", START + 0x48))
        self.assertEqual(Wanted.parse(rom, "price").name, "hen_price")
        self.assertEqual(Wanted.parse(rom, "feed", "src/cow.cpp").name, "cow_feed")
        rom.functions["main", 0] = Function("main", 0, 4, "hen_feed", False, "src/hen.cpp", True)
        with self.assertRaisesRegex(UserError, "2 functions could be feed"):
            Wanted.parse(rom, "feed", "src/egg.cpp")
        self.assertEqual(Wanted.parse(rom, "Egg::operator===0x02000048").name, "Egg::operator==")
        with self.assertRaisesRegex(UserError, "no function Egg::operator==."):
            Wanted.parse(rom, "Egg::operator==")


if __name__ == "__main__":
    unittest.main()
