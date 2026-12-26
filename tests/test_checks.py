"""What the checks find in a small game, and when they are run again. No compiler or ROM is needed."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kiloflop.checks import CHECKS, Report, docs, format, libraries, lint, names, source
from kiloflop.checks.run import RUN_AGAIN, result_of
from kiloflop.checks.symbols import target_in_rom
from kiloflop.checks.tree import Tree
from kiloflop.errors import UserError
from kiloflop.formats.dsd import Reference
from kiloflop.game import Game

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
words = "words.toml"
""",
    "libraries.toml": """
[[library]]
name = "sdk"
repository = "https://example.com/sdk"
commit = "1234"
sources = "recipes.txt"
""",
    "recipes.txt": "src/lib/tick.c\n  from tick.c\n  = 1-2\n  + our_line();\n",
    "vendor/sdk/.kiloflop": "1234\n",
    "vendor/sdk/tick.c": "one();\ntwo();\nthree();\n",
    "src/lib/tick.c": "one();\ntwo();\nour_line();\n",
    "config/config.yaml": "rom_config: ../rom/config.yaml\nmain_module:\n  name: main\n  object: main.bin\n"
                          "  delinks: delinks.txt\n  symbols: symbols.txt\n  relocations: relocs.txt\n"
                          "autoloads: []\noverlays: []\n",
    "config/delinks.txt": "    .text start:0x02000000 end:0x02000010 kind:code align:4\n\n"
                          "src/farm/hen.cpp:\n    complete\n    .text start:0x02000000 end:0x02000010\n",
    "config/symbols.txt": "hen_feed kind:function(arm,size=0x10) addr:0x02000000\n",
    "names.yaml": "functions:\n  - addr: 0x02000000\n    name: hen_feed\n",
    "words.toml": """
[look]
files = ["src/farm/*", "docs/*"]
kept_names = ["FALSE_*"]
[words]
colour = "color"
[names]
ANIMAL_HEN_S = "ANIMAL_CHICK"
[parts]
LILY = "LANNA"
WITCH = "WITCH_PRINCESS"
""",
    "src/farm/hen.cpp": "int hen_feed(int amount) {\n    return amount;\n}\n",
    "docs/README.md": "[The hens](hens.md#feeding) and [the web](https://example.com)\n",
    "docs/hens.md": "# Hens\n",
}


class ChecksTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        for path, text in FILES.items():
            self.write(path, text)
        subprocess.run(["git", "init", "--quiet"], cwd=self.folder, check=True)

    def write(self, path: str, text: str) -> None:
        (self.folder / path).parent.mkdir(parents=True, exist_ok=True)
        (self.folder / path).write_text(text, encoding="utf-8", newline="\n")

    def problems(self, check) -> list[str]:
        self.tree = Tree(Game.load(self.folder))
        return check.check(self.tree).problems

    def test_a_game_in_order(self):
        for check in (docs, libraries, names, source):
            self.assertEqual(self.problems(check), [], check.__name__)

    def test_a_check_says_what_it_read(self):
        self.problems(names)
        self.assertLessEqual({"src/farm", "src/farm/hen.cpp", "words.toml", "names.yaml", "config/symbols.txt"},
                             self.tree.seen)

    def test_the_folders_where_a_new_file_would_matter(self):
        tree = Tree(Game.load(self.folder))
        tree.files("src/farm/*.cpp")
        self.assertEqual(tree.seen, {".", "src", "src/farm", "src/farm/hen.cpp"})

    def assert_source(self, line: str, problem: str) -> None:
        self.write("src/farm/hen.cpp", f"int x;\n{line}\n")
        found = self.problems(source)
        self.assertEqual(len(found), 1, f"{line} gives {found}")
        self.assertRegex(found[0], f"^src/farm/hen.cpp:2: .*{re.escape(problem)}")

    def test_forced_matches(self):
        self.assert_source("asm void nop();", "assembly")
        self.assert_source("int age = *(int *)((char *)hen + 0x10);", "by its offset")
        self.assert_source("int age = ((u8 *)hen)[12];", "by its offset")
        self.assert_source("((void (*)(int))hen_feed)(3);", "through a cast")
        self.assert_source("    age = age;", "does nothing")
        self.assert_source("int *eggs = (int *)0x02123456;", "the address 0x02123456")
        self.assert_source("/* FAKEMATCH: the volatile */", "FAKEMATCH")

    def test_what_only_looks_forced(self):
        self.write("src/farm/hen.cpp", "\n".join([
            "/* asm, and the address 0x02123456 */", 'const char *text = "asm 0x02123456";',
            "u32 vram = 0x06000000;", "char *next = text + 1;", "int twice = age * 12;",
            "age = age; // source-ok: the original has it too",
            "/* source-ok: the start-up code\n * has to know it */", "int *start = (int *)0x02000400;"]))
        self.assertEqual(self.problems(source), [])

    def test_a_source_that_is_not_in_the_game(self):
        self.write("src/farm/cow.cpp", "")
        self.assertRegex("".join(self.problems(source)), "^src/farm/cow.cpp: no delinks.txt")

    def test_an_assembly_file(self):
        self.write("config/delinks.txt", FILES["config/delinks.txt"].replace("hen.cpp", "hen.s"))
        (self.folder / "src/farm/hen.cpp").unlink()
        self.write("src/farm/hen.s", "hen_feed:\n    bx lr\n")
        self.assertEqual(self.problems(source), ["src/farm/hen.s:1: assembly. Write it in C++"])
        self.write("src/farm/hen.s", "; source-ok: the original is assembly too\nhen_feed:\n    bx lr\n")
        self.assertEqual(self.problems(source), [])
        self.write("src/farm/cow.s", "; source-ok: the original is assembly too\n")
        self.assertRegex("".join(self.problems(source)), "^src/farm/cow.s: no delinks.txt")

    def test_where_a_reference_leads(self):
        """A pointer, one to Thumb code, a call to 0x02000010 from 0x02000000, and the same call in Thumb code."""
        for kind, contents, target in (("load", "10000002", 0x02000010), ("load", "11000002", 0x02000010),
                                       ("arm_call", "020000eb", 0x02000010), ("arm_call", "fdffffeb", 0x01FFFFFC),
                                       ("arm_call_thumb", "010000fb", 0x0200000E),
                                       ("thumb_call", "00f006f8", 0x02000010),
                                       ("thumb_call_arm", "00f006e8", 0x02000010)):
            reference = Reference(0x02000000, kind, 0x02000010)
            self.assertEqual(target_in_rom(reference, bytes.fromhex(contents)), target, kind)

    def test_a_replaced_word(self):
        for line, found in (("the colour of an egg", '"colour": write color'), ("ANIMAL_HEN_S", "write ANIMAL_CHICK"),
                            ("LilyHouse", "with LANNA"), ("_Z8lily_eggv", "with LANNA"),
                            ("witch_house", "with WITCH_PRINCESS")):
            self.write("docs/hens.md", f"# Hens\n{line}\n")
            problems = self.problems(names)
            self.assertEqual(len(problems), 1, f"{line} gives {problems}")
            self.assertTrue(problems[0].startswith("docs/hens.md:2: ") and found in problems[0], problems[0])

    def test_a_word_that_is_right(self):
        for line in ("LILY", "witch_princess_house", "FALSE_LILY", "the colour <!-- word-ok: a title -->"):
            self.write("docs/hens.md", line)
            self.assertEqual(self.problems(names), [], line)

    def test_two_names_for_one_address(self):
        self.write("names.yaml", "functions:\n  - {addr: 0x02000000, name: hen_eat}\n")
        self.assertRegex("".join(self.problems(names)), "main 0x02000000: symbols.txt has hen_feed.*hen_eat")

    def test_a_name_that_somebody_made_up(self):
        self.write("names.yaml", "functions:\n")
        for name, count in (("hen_feed", 1), ("_ZN3Hen4feedEv", 1), ("func_02000000", 0),
                            ("_ZN3Hen13func_02000000Ev", 0), ("_ZN3HenC1Ev", 0), ("_ZThn8_N3Hen4feedEv", 0)):
            self.write("config/symbols.txt", f"{name} kind:function(arm,size=0x10) addr:0x02000000\n")
            self.assertEqual(len(self.problems(names)), count, name)
        self.write("config/symbols.txt", FILES["config/symbols.txt"])
        self.write("config/delinks.txt", FILES["config/delinks.txt"].replace("src/farm", "src/lib"))
        self.assertEqual(self.problems(names), [])          # a library has its own names

    def test_a_check_that_only_counts(self):
        self.write("config/symbols.txt", FILES["config/symbols.txt"].replace("hen_feed", "hen_eat"))
        for setting, outcome, code in (("", "failed", 1), ('count_only = ["names"]\n', "counted", 0)):
            self.write("kiloflop.toml", FILES["kiloflop.toml"] + setting)
            by_name = {check.name: check for check in CHECKS}
            result, report = result_of(by_name["names"], Tree(Game.load(self.folder)))
            self.assertEqual(result, outcome)
            for check in CHECKS:
                self.write(f"build/check/{check.name}.json", json.dumps(
                    {"outcome": result, "summary": "", "problems": report.problems} if check.name == "names" else
                    {"outcome": "passed", "summary": "", "problems": []}))
            printed = subprocess.run([sys.executable, "-m", "kiloflop.checks.report"], cwd=self.folder, text=True,
                                     capture_output=True)
            self.assertEqual(printed.returncode, code)
            self.assertRegex(printed.stdout, f"names +{outcome} +1 problem")

    def test_a_setting_that_leads_nowhere(self):
        self.write("rom/config.yaml", "")
        by_name = {check.name: check for check in CHECKS}
        for check, setting in (("names", "names"), ("names", "words"), ("data", "data_formats")):
            with self.subTest(setting):
                config = re.sub(rf"{setting} = .*\n", "", FILES["kiloflop.toml"])
                self.write("kiloflop.toml", f'{config}{setting} = "gone/farm"\n')
                tree = Tree(Game.load(self.folder))
                self.assertEqual(result_of(by_name[check], tree), ("failed", Report(0, "", [
                    f"gone/farm does not exist.\n`{setting}` under [checks] in kiloflop.toml says where it is."])))
                self.assertIn(RUN_AGAIN, tree.seen)

    def test_a_changed_library_file(self):
        self.write("src/lib/tick.c", "one();\n")
        self.assertRegex("".join(self.problems(libraries)), "^src/lib/tick.c is not what its recipe makes")

    def test_documents(self):
        self.write("docs/README.md", "[gone](cows.md)\n`[code](x.md)`\n```\n[code](y.md)\n```\n")
        self.write("config/notes.txt", "a\n<<<<<<< ours\nb\n")
        self.assertEqual(self.problems(docs), ["config/notes.txt:2: finish this merge, and take out the marks",
                                               "docs/README.md:1: there is no cows.md in the repository"])

    def test_a_merge_that_is_not_finished_in_delinks(self):
        self.write("config/delinks.txt", FILES["config/delinks.txt"] + "=======\n")
        with self.assertRaisesRegex(UserError, "delinks.txt:6: this is not a line that dsd writes: ======="):
            self.problems(source)

    def test_the_five_results(self):
        tree = Tree(Game.load(self.folder))
        by_name = {check.name: check for check in CHECKS}
        self.assertEqual(result_of(by_name["docs"], tree)[0], "passed")
        self.assertEqual(result_of(by_name["modules"], tree), ("skipped", Report(0, "needs your ROM")))
        self.assertEqual(result_of(by_name["format"], tree)[0], "skipped")
        self.write("words.toml", "[look\n")
        self.assertEqual(result_of(by_name["names"], tree)[0], "failed")
        self.write("kiloflop.toml", FILES["kiloflop.toml"] + 'count_only = ["source"]\n')
        self.write("src/farm/cow.cpp", "")
        self.assertEqual(result_of(by_name["source"], Tree(Game.load(self.folder)))[0], "counted")
        self.write("words.toml", "")
        self.write("names.yaml", "functions:\n  - addr: 0x02000000\n")
        self.assertEqual(result_of(by_name["names"], tree)[0], "broken")

    def test_a_check_that_looked_at_nothing_has_not_passed(self):
        self.write(".clang-format", "BasedOnStyle: LLVM\n")
        self.write(".clang-tidy", "")
        config = self.folder / "kiloflop.toml"
        config.write_text(config.read_text().replace("src/farm/*", "src/ranch/*"))
        self.write("libraries.toml", "")
        self.write("names.yaml", "functions:\n")
        self.write("config/symbols.txt", "")
        tree = Tree(Game.load(self.folder))
        for check in CHECKS:
            if check.name in ("format", "lint", "source", "names", "libraries"):
                self.assertEqual(result_of(check, tree),
                                 ("skipped", Report(0, f"needs {check.subject}, and found none")), check.name)

    def test_what_was_skipped_is_said_at_the_end(self):
        for check in CHECKS:
            skipped = check.name in ("gcc", "data")
            result = {"outcome": "skipped", "summary": "needs GCC"} if skipped else {"outcome": "passed", "summary": ""}
            self.write(f"build/check/{check.name}.json", json.dumps({**result, "problems": []}))
        report = subprocess.run([sys.executable, "-m", "kiloflop.checks.report"], cwd=self.folder, text=True,
                                capture_output=True)
        self.assertEqual(report.returncode, 0)
        self.assertTrue(report.stdout.endswith("nobody looked: gcc (needs GCC), data (needs GCC).\n"), report.stdout)

    def test_an_exception_from_lint_has_a_reason(self):
        self.write(".clang-tidy", "")
        self.write("build/lint/src/farm/hen.cpp.txt", "")
        self.write("src/farm/hen.cpp", "int a; // NOLINT(some-rule): the formula's letter\n"
                   "int b; // NOLINT(some-rule)\nint c; // NOLINT\n// NOLINTBEGIN(some-rule): a\n// NOLINTEND\n")
        self.assertEqual([problem.split(": ")[0] for problem in self.problems(lint)],
                         ["src/farm/hen.cpp:2", "src/farm/hen.cpp:3"])

    def test_the_layout_of_the_code(self):
        self.write(".clang-format", "BasedOnStyle: LLVM\n")
        self.write("src/farm/hen.cpp", "int  hens;\n")
        self.assertEqual(self.problems(format), ["src/farm/hen.cpp:1: run `kiloflop fix src/farm/hen.cpp`"])


if __name__ == "__main__":
    unittest.main()
