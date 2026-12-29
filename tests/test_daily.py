"""Renaming, the files for objdiff and decomp.me, and the figures. No compiler or ROM is needed."""
from __future__ import annotations

import contextlib
import io
import subprocess
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from kiloflop.build.place import linked_files, make_plans
from kiloflop.diff import function_pairs, summary
from kiloflop.editor.context import headers_entered, with_headers
from kiloflop.editor.objdiff import category_of_gap
from kiloflop.errors import UserError
from kiloflop.formats.elf import SHF_ALLOC, SHT_PROGBITS, Section, Symbol
from kiloflop.game import Game
from kiloflop.progress import arm7_row, figures, percent
from kiloflop.rename import Name, rename, renamed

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
flags = []
irq_stack_size = 0
system_stack_size = 0
[checks]
own_code = ["src/farm/*"]
names = "names.yaml"
""",
    ".clang-format": "BasedOnStyle: LLVM\n",
    "config/config.yaml": "rom_config: ../rom/config.yaml\nmain_module:\n  name: main\n  object: main.bin\n"
                          "  delinks: delinks.txt\n  symbols: symbols.txt\n  relocations: relocs.txt\n"
                          "autoloads: []\noverlays: []\n",
    "config/delinks.txt": "    .text start:0x02000000 end:0x02000040 kind:code align:4\n\n"
                          "src/farm/hen.cpp:\n    complete\n    .text start:0x02000000 end:0x02000030\n\n"
                          "src/lib/tick.c:\n    complete\n    .text start:0x02000030 end:0x02000040\n",
    "config/symbols.txt": "_ZN3Hen3layEi kind:function(arm,size=0x10) addr:0x02000000\n"
                          "_ZN3Hen4feedEv kind:function(arm,size=0x10) addr:0x02000010\n"
                          "_ZN3Cow4feedEP3Hen kind:function(arm,size=0x10) addr:0x02000020\n"
                          "OS_Tick kind:function(arm,size=0x10) addr:0x02000030\n",
    "names.yaml": "# The farm\nfunctions:\n  - addr: 0x02000000\n    name: _ZN3Hen3layEi\n    aka: hen_lay\n"
                  "    comment: \"Hen::lay, by its message\"\n  - addr: 0x02000010\n    name: _ZN3Hen4feedEv\n",
    "src/farm/hen.cpp": '#include "Hen.hpp"\n// Hens lay in the morning.\n'
                        'void Hen::lay(int eggs) { print("lay", eggs); }\n'
                        "void Hen::feed() {}\nvoid Cow::feed(Hen *hen) { hen->lay(1); }\n",
    "docs/hens.md": "Hens lay eggs. See Hen.\n",
}


class SmallGameTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name, text in FILES.items():
            path = self.folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        subprocess.run(["git", "init", "-q"], cwd=self.folder, check=True)

    def rename(self, *arguments) -> str:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rename(Game.load(self.folder), *arguments)
        return output.getvalue()

    def text(self, path: str) -> str:
        return (self.folder / path).read_text()

    def test_a_member(self):
        output = self.rename("Hen::lay", "Hen::lay_eggs")
        self.assertIn("_ZN3Hen8lay_eggsEi kind", self.text("config/symbols.txt"))
        self.assertIn("    name: _ZN3Hen8lay_eggsEi\n    aka: [hen_lay, _ZN3Hen3layEi]\n", self.text("names.yaml"))
        source = self.text("src/farm/hen.cpp")
        self.assertIn('void Hen::lay_eggs(int eggs) { print("lay", eggs); }', source)
        self.assertIn("hen->lay_eggs(1)", source)
        self.assertIn("// Hens lay in", source)                         # an ordinary word, so it is only listed
        self.assertIn("docs/hens.md:1", output)

    def test_a_class(self):
        self.rename("Hen", "Chicken")
        symbols = self.text("config/symbols.txt")
        self.assertIn("_ZN7Chicken3layEi", symbols)
        self.assertIn("_ZN3Cow4feedEP7Chicken", symbols)
        self.assertIn('#include "Hen.hpp"', self.text("src/farm/hen.cpp"))
        self.assertIn("void Cow::feed(Chicken *hen)", self.text("src/farm/hen.cpp"))

    def test_what_it_refuses(self):
        before = {name: self.text(name) for name in FILES}
        for old, new, message in (("Hen::feed", "Hen::eat", "feed is also a name in Cow"),
                                  ("OS_Tick", "tick", "src/lib/tick.c, which is not the project's own code"),
                                  ("Hen::lay", "Cow::lay", "would move to Cow"),
                                  ("Hen::lay", "Hen::lay eggs", "is not a name"),
                                  ("Hen::eggs", "Hen::egg_count", "No symbol is called Hen::eggs. If it is a field"),
                                  ("Goat", "Sheep", "Nothing here is called Goat")):
            with self.assertRaisesRegex(UserError, message):
                self.rename(old, new)
        self.assertEqual(before, {name: self.text(name) for name in FILES})

    def test_a_file_of_names_in_another_layout(self):
        for entry in ("- addr: 33554432\n  name: _ZN3Hen3layEi\n", "  - name: _ZN3Hen3layEi\n    addr: 0x02000000\n",
                      "  - {addr: 0x02000000, name: _ZN3Hen3layEi}\n"):
            (self.folder / "names.yaml").write_text(f"functions:\n{entry}")
            with self.subTest(entry), self.assertRaisesRegex(UserError, "names.yaml has _ZN3Hen3layEi, but not in the"):
                self.rename("Hen::lay", "Hen::lay_eggs")
            self.assertEqual(self.text("config/symbols.txt"), FILES["config/symbols.txt"])

    def test_only_the_symbols(self):
        self.rename("Hen::feed", "Hen::eat", True)
        self.assertIn("_ZN3Hen3eatEv", self.text("config/symbols.txt"))
        self.assertIn("_ZN3Cow4feedEP3Hen", self.text("config/symbols.txt"))
        self.assertEqual(self.text("src/farm/hen.cpp"), FILES["src/farm/hen.cpp"])

    def test_the_compilers_names(self):
        for symbol, old, expected in (
                ("_ZN4Coop3HenC1EPS_", "Hen", "_ZN4Coop3newC1EPS_"),
                ("_ZN5ArrayI3HenLi12EE4sizeEv", "size", "_ZN5ArrayI3HenLi12EE3newEv"),
                ("_ZN5Vec203addES0_S0_", "add", "_ZN5Vec203newES0_S0_"),
                ("_ZTV3Hen", "Hen", "_ZTV3new"), ("count$12", "count", "new$12"), ("hen$eggs", "hen", "hen$eggs"),
                ("feed@hen", "feed", "new@hen")):
            self.assertEqual(renamed(symbol, Name("", old), "new"), expected)

    def test_a_function_that_does_not_match_yet_is_only_compared(self):
        (self.folder / "config/delinks.txt").write_text(FILES["config/delinks.txt"].replace(
            "src/farm/hen.cpp:\n    complete\n    .text start:0x02000000 end:0x02000030",
            "src/farm/hen.cpp:\n    complete\n    .text start:0x02000000 end:0x02000020\n\n"
            "src/farm/hen@02000020.cpp:\n    .text start:0x02000020 end:0x02000030"))
        game = Game.load(self.folder)
        in_the_game, _ = make_plans(game, linked_files(game.modules))
        compared, _ = make_plans(game, linked_files(game.modules), unfinished="src/farm/hen.cpp")
        self.assertEqual([len(plans["src/farm/hen.cpp"]["objects"]) for plans in (in_the_game, compared)], [1, 2])
        self.assertFalse(in_the_game["src/farm/hen.cpp"]["keep_new"])

    def test_whose_a_function_without_a_source_is(self):
        (self.folder / "config/delinks.txt").write_text(
            "    .text start:0x02000000 end:0x02000050 kind:code align:4\n\n" + "".join(
                f"src/{name}:\n    complete\n    .text start:0x020000{start} end:0x020000{start}\n\n"
                for name, start in (("farm/hen.cpp", 10), ("lib/tick.c", 30), ("lib/tock.c", 50))))
        game = Game.load(self.folder)
        gap = {"name": "_dsd_gap@main_0", "target_path": "gap.o"}
        for address, section, category in ((0x02000020, ".text", ["game"]), (0x02000040, ".text", ["library"]),
                                           (0x02000060, ".text", ["game"]), (0x02000040, ".bss", [])):
            contents = Section(section, SHT_PROGBITS, SHF_ALLOC, 4, 4, bytes(4))
            cut = SimpleNamespace(symbols=[Symbol("func", contents)])
            with patch("kiloflop.editor.objdiff.ObjectFile.read", return_value=cut):
                self.assertEqual(category_of_gap(game, gap, linked_files(game.modules), {"main": {"func": address}}),
                                 category)


class DiffTest(unittest.TestCase):
    def test_a_source_with_nothing_of_the_name(self):
        """objdiff leaves the list out when an object has no symbols."""
        original = {"symbols": [{"name": "func_02000000", "kind": "SYMBOL_FUNCTION", "size": "4"}]}
        text = summary("src/hen.cpp", function_pairs({"left": original, "right": {}}), [])
        self.assertIn("0 of 1 functions match.\n     0%  func_02000000  not in yours\n", text)
        self.assertIn('extern "C"', text)


class ContextTest(unittest.TestCase):
    def test_only_the_headers_that_the_compiler_entered(self):
        with tempfile.TemporaryDirectory() as folder:
            hen, types = Path(folder, "hen.h"), Path(folder, "types.h")
            hen.write_text('#include "types.h"\n#ifdef PC\n#include "pc.h"\n#endif\nstruct Hen; // a hen\n')
            types.write_text("#ifndef TYPES\n#define TYPES\ntypedef int s32;\n#endif\n")
            entered = headers_entered(f'#line 1 "a.cpp"\t/* stack depth 0 */\n'
                                      f'#line 1 "(command-line defines)"\t/* stack depth 1 */\n'
                                      f'#line 1 "a.cpp"\t/* stack depth 0 */\n'
                                      f'#line 1 "{hen}"\t/* stack depth 1 */\n#line 1 "{types}"\t/* stack depth 2 */\n'
                                      f'#line 2 "{hen}"\t/* stack depth 1 */\n#line 2 "a.cpp"\t/* stack depth 0 */\n'
                                      f'#line 1 "{types}"\t/* stack depth 1 */\n')
            self.assertEqual(entered, deque([hen, types, types]))
            context = with_headers('#include "hen.h"\n#include "types.h"\n', entered, set())
            self.assertEqual(context.count("typedef int s32;"), 1)
            self.assertIn("#ifdef PC\n\n#endif\nstruct Hen;", context)


class ProgressTest(unittest.TestCase):
    def test_only_a_finished_game_says_100(self):
        self.assertEqual([percent(99_999, 100_000), percent(1, 1), percent(1, 3)], ["99.99%", "100%", "33.33%"])

    def test_the_report_leaves_out_zeros(self):
        measures = {"total_code": "200", "matched_functions": 2, "total_functions": 4}
        self.assertEqual(figures({"categories": [{"name": "Game code", "measures": measures}]}),
                         [("Game code: functions", 2, 4), ("Game code: bytes of code", 0, 200)])

    def test_the_gaps_of_the_arm7_program(self):
        with tempfile.TemporaryDirectory() as folder:
            layout, original = Path(folder, "layout.txt"), Path(folder, "arm7.bin")
            layout.write_text("static STATIC 0x02380000\nautoload MAIN 0x037f8000\ngap 0x037f8000 0x037f8010 (.text)\n"
                              "gap 0x037f8010 0x037f8020 (.bss)\nautoload WRAM 0x0380f000\n")
            original.write_bytes(bytes(100))
            game = SimpleNamespace(arm7=SimpleNamespace(layout=layout), original_arm7=original)
            self.assertEqual(arm7_row(game), [("ARM7 program: bytes", 84, 100)])
        self.assertEqual(arm7_row(SimpleNamespace(arm7=None)), [])


if __name__ == "__main__":
    unittest.main()
