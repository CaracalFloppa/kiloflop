"""Finding addresses that are written as numbers, and moving a whole game. The objects are made here, and what the
linker would write as well."""
from __future__ import annotations

import contextlib
import io
import re
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kiloflop import shift as command
from kiloflop.checks import addresses
from kiloflop.checks.tree import Tree
from kiloflop.errors import UserError
from kiloflop.formats.elf import (
    SHF_ALLOC,
    SHF_EXECUTE,
    SHT_NOBITS,
    SHT_PROGBITS,
    Binding,
    Relocation,
    Section,
    Symbol,
    SymbolKind,
    write_object,
)
from kiloflop.game import Game
from kiloflop.shift import EVERY, FIRST, FURTHER, Rom, leave_room, shift, with_longer_files

# A main program with its start at 0x02000800, a fast memory, and two overlays that take each other's place.
MODULE = "- name: {0}\n  object: {0}.bin\n  delinks: {0}/delinks.txt\n  symbols: {0}/symbols.txt\n" \
         "  relocations: {0}/relocs.txt\n"
FILES = {
    "kiloflop.toml": """
[game]
name = "farm"
title = "Farm"
rom = "farm.nds"
rom_sha1 = ""
dsd_config = "config/config.yaml"
[compile]
[link]
linker = "2.0/sp1p5"
flags = ["-m", "Entry"]
irq_stack_size = 0
system_stack_size = 0
[checks]
own_code = ["src/farm/*"]
""",
    "config/config.yaml": "rom_config: ../rom/config.yaml\nmain_module:\n"
                          + re.sub("(?m)^..", "  ", MODULE).format("main")
                          + "autoloads:\n" + MODULE.format("itcm") + "overlays:\n" + MODULE.format("ov000")
                          + MODULE.format("ov001"),
    "rom/config.yaml": "",
    "config/main/delinks.txt": "    .text start:0x02000000 end:0x02000900 kind:code align:32\n"
                               "    .data start:0x02000900 end:0x02000a00 kind:data align:32\n\n"
                               "src/lib/start.c:\n    complete\n    .text start:0x02000800 end:0x02000810\n\n"
                               "src/farm/hen.cpp:\n    complete\n    .text start:0x02000810 end:0x02000900\n"
                               "    .data start:0x02000900 end:0x02000a00\n",
    "config/main/symbols.txt": "Entry kind:function(arm,size=0x10) addr:0x02000800\n"
                               "lay kind:function(arm,size=0x20) addr:0x02000810\n"
                               "feed kind:function(thumb,size=0xd0) addr:0x02000830\n"
                               "s_eggs kind:data(any) addr:0x02000900\n"
                               "s_nests kind:data(any) addr:0x02000980\n",
    "config/main/relocs.txt": "from:0x02000904 kind:load to:0x02000830 module:main\n",
    "config/itcm/delinks.txt": "    .text start:0x01ff8000 end:0x01ff8100 kind:code align:32\n",
    "config/itcm/symbols.txt": "interrupt kind:function(arm,size=0x100) addr:0x01ff8000\n",
    "config/itcm/relocs.txt": "",
    "src/farm/hen.cpp": "void lay() {}\n",
}
for number, name in enumerate(("coop", "barn")):
    FILES |= {f"config/ov00{number}/delinks.txt": "    .text start:0x02000a00 end:0x02000b00 kind:code align:32\n\n"
                                                  f"src/farm/{name}.cpp:\n    complete\n"
                                                  "    .text start:0x02000a00 end:0x02000b00\n",
              f"config/ov00{number}/symbols.txt": f"open_{name} kind:function(arm,size=0x100) addr:0x02000a00\n",
              f"config/ov00{number}/relocs.txt": "", f"src/farm/{name}.cpp": ""}
SCRIPT = """\
MEMORY {
    ARM9 : ORIGIN = 0x02000000 > build/arm9.bin
}
SECTIONS {
    .arm9 : {
        ARM9_TEXT_START = .;
        gap.o(.text)
        start.o(.text)
        start.o(.rodata)
        hen.o(.text)
        cow.o(.text)
        ARM9_TEXT_END = .;
        ARM9_CTOR_START = .;
        hen.o(.ctor)
        ARM9_CTOR_END = .;
        ARM9_DATA_START = .;
        hen.o(.data)
        cow.o(.data)
        ARM9_DATA_END = .;
        ARM9_BSS_START = .;
        ARM9_BSS_END = .;
    } > ARM9
    .ov000 : {
        OV000_TEXT_START = .;
        coop.o(.text)
        OV000_TEXT_END = .;
    } > OV000
}
"""


def words(*numbers: int) -> bytes:
    return struct.pack(f"<{len(numbers)}I", *numbers)


def small_rom(*overlays: tuple[int, bytes, int], program: bytes = b"main") -> bytes:
    """A header, the program, two tables, and the files. An overlay is its address, contents and .bss."""
    files, table = 0x200, 0x400 + len(program)
    rom = bytearray(0x400) + program + bytes(len(overlays) * 32)
    for index, (address, contents, bss_size) in enumerate(overlays):
        struct.pack_into("<2I", rom, files + index * 8, len(rom), len(rom) + len(contents))
        struct.pack_into("<8I", rom, table + index * 32, index, address, len(contents), bss_size, 0, 0, index, 0)
        rom += contents
    struct.pack_into("<4I", rom, 0x48, files, len(overlays) * 8, table, len(overlays) * 32)
    second = len(rom) + 64                                      # the second CPU's program, behind all of this
    rom += bytes(64) + b"second"
    struct.pack_into("<4I", rom, 0x20, 0x400, 0, 0, len(program))
    struct.pack_into("<I", rom, 0x30, second)
    struct.pack_into("<I", rom, 0x80, len(rom))
    return bytes(rom)


class ShiftTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()             # Windows can give it as C:\Users\RUNNER~1
        for path, text in FILES.items():
            self.write(path, text)
        subprocess.run(["git", "init", "--quiet"], cwd=self.folder, check=True)
        self.objects: list[str] = []
        self.made("src/lib/start.o", "Entry", words(0xE12FFF1E))

    def write(self, path: str, text: str) -> None:
        (self.folder / path).parent.mkdir(parents=True, exist_ok=True)
        (self.folder / path).write_text(text, encoding="utf-8", newline="\n")

    def made(self, path: str, name: str, contents: bytes, kind: str = ".text", numbers_from: int | None = None,
             uses: dict[int, str] | None = None, mark: str = "$a", others: tuple[Symbol, ...] = ()) -> None:
        """Write one of the game's objects, with one function or variable. From `numbers_from` on are the numbers that
        the function reads. `uses` has the names that the linker fills in."""
        is_code = kind == ".text"
        section = Section(kind, SHT_PROGBITS, SHF_ALLOC | SHF_EXECUTE * is_code, len(contents), 4, contents)
        symbols = [Symbol(name, section, 0, len(contents), SymbolKind.FUNCTION if is_code else SymbolKind.OBJECT)]
        if is_code:
            symbols.append(Symbol(mark, section, 0, binding=Binding.LOCAL))
        if numbers_from is not None:
            symbols.append(Symbol("$d", section, numbers_from, binding=Binding.LOCAL))
        for offset, used in (uses or {}).items():
            symbols.append(Symbol(used))
            section.relocations.append(Relocation(offset, 2, symbols[-1], 0))
        write_object(self.folder / "build/link" / path, [section], [*symbols, *others], 0)
        self.objects.append(path)
        self.write("build/link/objects.txt", "".join(f"{each}\n" for each in self.objects))

    def found(self) -> tuple[list[str], list[str]]:
        sure, unsure, self.unused = addresses.find(Tree(Game.load(self.folder)))
        return [addresses.line_about(each) for each in sure], [addresses.line_about(each) for each in unsure]

    def assert_found(self, *starts: str) -> None:
        sure, _ = self.found()
        self.assertEqual(len(sure), len(starts), sure)
        for line, start in zip(sure, starts, strict=True):
            self.assertTrue(line.startswith(start), f"{line!r} doesn't start with {start!r}")


class AddressesTest(ShiftTest):
    def test_a_name_is_fine(self):
        self.made("src/farm/hen.o", "lay", words(0xE59F0000, 0xE12FFF1E, 0), numbers_from=8, uses={8: "s_eggs"})
        self.assertEqual(self.found(), ([], []))

    def test_right_behind_the_start_of_a_memory(self):
        self.write("config/itcm/symbols.txt", "table kind:data(any) addr:0x01ff8000\n")
        self.made("src/farm/hen.o", "lay", words(0xE59F0000, 0x01FF8004, 0x01FF802B), numbers_from=4)
        self.assert_found("src/farm/hen.cpp: lay has the number 0x01ff8004, an address inside table.")

    def test_a_number_among_the_code(self):
        self.made("src/farm/hen.o", "lay", words(0xE59F0000, 0xE12FFF1E, 0x02000980, 0x02000831), numbers_from=8)
        self.assert_found("src/farm/hen.cpp: lay has the number 0x02000980, the address of s_nests.",
                          "src/farm/hen.cpp: lay has the number 0x02000831, the address of feed.")

    def test_a_place_inside_a_variable(self):
        self.made("src/farm/hen.o", "lay", words(0xE59F0000, 0x02000984, 0x02000985), numbers_from=4)
        self.assert_found("src/farm/hen.cpp: lay has the number 0x02000984, an address inside s_nests.",
                          "src/farm/hen.cpp: lay has the number 0x02000985, an address inside s_nests.")

    def test_what_is_no_address(self):
        """The start of a memory, hardware, memory that both CPUs share, a memory's address with settings, and
        instructions."""
        self.made("src/farm/hen.o", "lay", words(0x02000980, 0x02000000, 0x01FF8000, 0x04000000, 0x027FFC00,
                                                 0x0200002B), numbers_from=4)
        self.assertEqual(self.found(), ([], []))

    def test_a_place_inside_a_function(self):
        """The even address of a Thumb function is one, too."""
        self.made("src/farm/hen.o", "lay", words(0xE59F0000, 0x02000814, 0x02000830), numbers_from=4)
        sure, unsure = self.found()
        self.assertEqual((sure, [re.findall("inside .*", line)[0] for line in unsure]),
                         ([], ["inside lay", "inside feed"]))

    def test_the_end_of_a_module(self):
        """Nothing starts there, but it moves as well."""
        self.made("src/farm/hen.o", "lay", words(0xE59F0000, 0x02000B00), numbers_from=4)
        self.assert_found("src/farm/hen.cpp: lay has the number 0x02000b00, the end of ov00")

    def test_overlays_in_the_same_place(self):
        """The name is of the overlay that the code is in."""
        self.made("src/farm/barn.o", "open_barn", words(0xE59F0000, 0x02000A00), numbers_from=4)
        self.assert_found("src/farm/barn.cpp: open_barn has the number 0x02000a00, the address of open_barn.")

    def test_random_bytes_in_front_of_the_program(self):
        self.write("config/main/symbols.txt", "halt kind:function(arm,size=0x10) addr:0x02000100\n"
                   + FILES["config/main/symbols.txt"])
        self.made("delinks/_dsd_gap@main_0.o", "halt", words(0xE12FFF1E, 0x02000980), numbers_from=4)
        self.assertEqual(self.found(), ([], []))

    def test_data(self):
        """relocs.txt says what the ROM has in s_eggs + 4. What it doesn't know is only a maybe, but in new data."""
        self.made("src/farm/hen.o", "s_eggs", words(0x02000810, 0x02000831, 0x02000984), kind=".data")
        sure, unsure = self.found()
        self.assertEqual([re.findall(r"0x\w+", line)[0] for line in (*sure, *unsure)], ["0x02000831", "0x02000810"])
        self.assertIn("take the line from:0x02000904 out of relocs.txt", sure[0])
        self.made("src/farm/cow.o", "s_new", words(0x02000810, 0x02000984), kind=".data")
        sure, unsure = self.found()
        self.assertIn("src/farm/cow.o: s_new has the number 0x02000810", "".join(sure))
        self.assertIn("src/farm/cow.o: s_new has the number 0x02000984", "".join(unsure))

    def test_a_name_that_is_a_number(self):
        """As `.set s_nests, 0x02000980` in an assembly file makes one."""
        absolute = Symbol("s_nests", None, 0x02000980, reserved_index=0xFFF1)
        self.made("src/farm/hen.o", "lay", words(0xE12FFF1E), others=(absolute,))
        self.assert_found("src/farm/hen.cpp: s_nests is 0x02000980, a number.")

    def test_a_jump_that_the_linker_does_not_know(self):
        self.made("src/farm/hen.o", "lay", words(0xEB000006, 0xEBFFFFFE, 0xE12FFF1E))     # one far, one to itself
        self.assert_found("src/farm/hen.cpp: lay jumps +0x20 bytes from offset 0x0")

    def test_a_call_in_thumb_code(self):
        self.made("src/farm/hen.o", "feed", struct.pack("<4H", 0xF7FF, 0xFFEE, 0x4770, 0x46C0), mark="$t")
        self.assert_found("src/farm/hen.cpp: feed jumps -0x20 bytes from offset 0x0")

    def test_a_jump_from_arm_to_thumb_and_back(self):
        self.made("src/farm/hen.o", "lay", words(0xFA000006, 0xE12FFF1E))
        self.assert_found("src/farm/hen.cpp: lay jumps +0x20 bytes from offset 0x0")
        self.made("src/farm/hen.o", "feed", struct.pack("<4H", 0xF7FF, 0xEFEE, 0x4770, 0x46C0), mark="$t")
        self.assert_found("src/farm/hen.cpp: feed jumps -0x20 bytes from offset 0x0")

    def test_an_overlay_that_uses_another_in_the_same_place(self):
        self.made("src/farm/coop.o", "open_coop", words(0xE12FFF1E, 0), uses={4: "open_barn"})
        self.made("src/farm/barn.o", "open_barn", words(0xE12FFF1E, 0), uses={4: "s_eggs"})
        self.assert_found("src/farm/coop.cpp: open_coop uses open_barn of ov001, but it is in ov000")

    def test_the_text_of_a_source(self):
        self.write("src/farm/hen.cpp", "// 0x02000980\nint *nests = (int *)0x2000980;\nu32 main = 0x02000000;\n"
                   "u32 video = 0x06000000, color = 0x02FF00FF, shared = 0x027FFC00, bits = 0x1FFFFFF;\n")
        self.made("src/farm/hen.o", "lay", words(0xE59F0000, 0x02000980), numbers_from=4)       # says the same again
        self.assert_found("src/farm/hen.cpp:2: the address 0x2000980 as a number.")

    def test_an_exception_for_a_source_is_not_for_a_library(self):
        self.write("kiloflop.toml", FILES["kiloflop.toml"] + '[[checks.fixed_address]]\nin = "src/farm/hen.cpp"\n'
                   'address = 0x02000984\nreason = "The hash that hens lay by."\n')
        self.write("src/farm/hen.cpp", "u32 hash = 0x02000984;\n")
        self.made("src/farm/hen.o", "lay", words(0xE59F0000, 0x02000984), numbers_from=4)
        self.assert_found()
        self.made("src/lib/start.o", "Entry", words(0xE59F0000, 0x02000984), numbers_from=4)
        self.assert_found("src/lib/start.c: Entry has the number 0x02000984, an address inside s_nests.")

    def test_without_a_rom(self):
        """Then nothing is linked, but the sources are there."""
        (self.folder / "rom/config.yaml").unlink()
        (self.folder / "build/link/objects.txt").unlink()
        self.write("src/farm/hen.cpp", "int *nests = (int *)0x02000980;\n")
        report = addresses.check(Tree(Game.load(self.folder)))
        self.assertEqual((len(report.problems), report.summary),
                         (1, "3 sources and headers. What is linked needs your ROM"))

    def test_an_exception(self):
        self.write("kiloflop.toml", FILES["kiloflop.toml"] + '[[checks.fixed_address]]\nin = "lay"\n'
                   'address = 0x02000984\nreason = "The hash that hens lay by."\n')
        self.made("src/farm/hen.o", "lay", words(0xE59F0000, 0x02000984), numbers_from=4)
        self.assert_found()
        self.made("src/farm/hen.o", "lay", words(0xE59F0000, 0), numbers_from=4)
        report = addresses.check(Tree(Game.load(self.folder)))
        self.assertEqual(len(report.problems), 1)
        self.assertIn("nothing in lay has the number 0x02000984 any more", report.problems[0])

    def test_an_exception_needs_a_reason(self):
        self.write("kiloflop.toml", FILES["kiloflop.toml"] + '[[checks.fixed_address]]\nin = "lay"\naddress = 1\n')
        with self.assertRaisesRegex(UserError, "reason"):
            Game.load(self.folder)


class CommandTest(ShiftTest):
    stays = False                       # whether the made-up linker leaves the main program in its place

    def test_the_room(self):
        script = SCRIPT.replace("        cow.o(.data)\n", "".join(f"        cow{n}.o(.data)\n" for n in range(1, 10)))
        lines = leave_room(script, "start.o").splitlines()
        added = [(line.split()[-1], follows.strip()) for line, follows in zip(lines, lines[1:], strict=False)
                 if ". + " in line]
        self.assertEqual(added, [(f"{FIRST};", "hen.o(.text)"), (f"{FIRST};", "hen.o(.data)"),
                                 (f"{FURTHER};", f"cow{EVERY}.o(.data)"), (f"{FURTHER};", "coop.o(.text)")])

    def test_a_fast_memory_that_is_almost_full(self):
        script = SCRIPT.replace("ARM9_", "ITCM_")
        self.assertIn(f". + {FIRST};", leave_room(script, "start.o"))
        self.assertNotIn(f". + {FIRST};", leave_room(script, "start.o", ("ITCM",)))
        marks = {"ITCM_TEXT_START": 0x01FF8000, "ITCM_BSS_END": 0x01FFFF00}
        self.assertEqual(command.full_memories(marks), ("ITCM",))
        self.assertEqual(command.full_memories(marks | {"ITCM_BSS_END": 0x01FF9000}), ())

    def test_the_original_to_compare_with(self):
        """Its overlays get zeros behind them: over their own .bss, and on until something else can be there."""
        original = small_rom((0x02000A00, b"coop", 16), (0x02000A00, b"barn", 0), (0x02000A40, b"pond", 0))
        shifted = small_rom((0x02000B00, b"coop" + bytes(12), 20), (0x02000B00, b"barn" + bytes(80), 0),
                            (0x02000B80, b"pond" + bytes(8), 0), program=b"main" + bytes(20))
        made = Rom(with_longer_files(original, shifted, 0x02000A48))
        contents = [(each.address, each.size, each.bss_size, made.file(each.file)) for each in made.overlays()]
        self.assertEqual(contents, [(0x02000A00, 16, 4, b"coop" + bytes(12)), (0x02000A00, 64, 0, b"barn" + bytes(60)),
                                    (0x02000A40, 8, 0, b"pond" + bytes(4))])
        size = made.number(Rom.PROGRAM_SIZE)
        self.assertEqual((size, made.contents[0x400:0x400 + size]), (24, b"main" + bytes(20)))

    def program(self, folder: Path, main: int, coop: int, barn: int, free: int) -> None:
        """What the linker writes: the program with all addresses."""
        def section(name: str, start: int, end: int, *symbols: tuple[str, int]) -> tuple[Section, list[Symbol]]:
            made = Section(name, SHT_NOBITS, SHF_ALLOC, 0, 4)
            return made, [*(Symbol(each, made, address, 4, SymbolKind.FUNCTION) for each, address in symbols),
                          Symbol(f"{name}_TEXT_START", made, start), Symbol(f"{name}_BSS_END", made, end)]
        parts = [section("ARM9", 0x02000000, main + 0x100, ("Entry", 0x02000800), ("lay", main)),
                 section("ITCM", 0x01FF8000, 0x01FF8100 + main % 0x100, ("interrupt", 0x01FF8000 + main % 0x100)),
                 section("OV000", coop, coop + 0x100, ("open_coop", coop + 4)),
                 section("OV001", barn, barn + 0x100, ("open_barn", barn + 4))]
        symbols = [symbol for _, found in parts for symbol in found]
        write_object(folder / "game.elf", [each for each, _ in parts],
                     [*symbols, Symbol("SDK_MAIN_ARENA_LO", parts[0][0], free)], 0)

    def shift(self, coop: int = 0x02000B00) -> str:
        self.made("src/farm/hen.o", "lay", words(0xE12FFF1E))
        self.write("build/link/arm9.lcf", SCRIPT.replace("        gap.o(.text)\n", ""))
        self.program(self.folder / "build/link", 0x02000810, 0x02000A00, 0x02000A00, 0x02000B00)

        def link(game: Game, folder: Path) -> None:
            self.assertIn(f". = . + {FIRST};", (folder / "arm9.lcf").read_text())
            self.assertTrue(all(Path(path).is_file() for path in (folder / "objects.txt").read_text().splitlines()))
            self.program(folder, 0x02000810 if self.stays else 0x02000890, coop, 0x02000B00, 0x02000C00)

        rom = small_rom((0x02000A00, b"coop", 0), (0x02000A00, b"barn", 0))
        output = io.StringIO()
        with (mock.patch.object(command, "link", link), mock.patch.object(command, "write_rom_config"),
              mock.patch.object(Game, "read_rom", return_value=rom),
              mock.patch.object(command, "write_rom", side_effect=lambda _game, _folder, path: path.write_bytes(rom)
                                ) as self.packed, contextlib.redirect_stdout(output)):
            try:
                shift(Game.load(self.folder))
            finally:
                self.output = output.getvalue()
        return self.output

    def test_what_it_says(self):
        output = self.shift()
        self.assertRegex(output, r"main +1 functions and variables moved, by 128 to 128 bytes, 1 stay in their place")
        self.assertRegex(output, r"ov001 +1 functions and variables moved, by 256 to 256 bytes\n")
        self.assertIn("The game has 256 bytes less memory to work with\n", output)
        self.assertIn("\nbuild/shift/farm-shifted.nds\nbuild/shift/farm-original.nds, to compare it with\n", output)
        self.assertIn("No address was found that is written as a number", output)

    def test_it_fails_after_the_rom_when_an_address_stays(self):
        self.made("src/farm/cow.o", "milk", words(0xE59F0000, 0x02000980), numbers_from=4)
        with self.assertRaisesRegex(UserError, "milk has the number 0x02000980"):
            self.shift()
        self.packed.assert_called_once()

    def test_modules_in_the_same_place(self):
        with self.assertRaisesRegex(UserError, "ARM9 and OV000 lie in the same place"):
            self.shift(coop=0x02000900)

    def test_a_module_that_stays(self):
        self.stays = True
        with self.assertRaisesRegex(UserError, "Nothing in main moved"):
            self.shift()

    def test_a_game_that_is_not_built(self):
        with self.assertRaisesRegex(UserError, "Run `ninja` there first"):
            shift(Game.load(self.folder))


if __name__ == "__main__":
    unittest.main()
