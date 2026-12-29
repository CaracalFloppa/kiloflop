"""A game with two versions of its ROM, from its config to the names for ninja. No compiler or ROM is needed."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kiloflop.checks import CHECKS, names, source
from kiloflop.checks.tree import Tree
from kiloflop.errors import UserError
from kiloflop.game import CompileSettings, Game
from kiloflop.graph import write_graph
from kiloflop.rename import rename
from kiloflop.setup.run import next_step, setup, version_of

GAME = f"""
[game]
name = "farm"
title = "Farm"
rom = "roms/farm.nds"
rom_sha1 = "{hashlib.sha1(b'first').hexdigest()}"
dsd_config = "first/config/config.yaml"
[flags]
revision = ["-DREVISION=0"]
common = ["-O4,p", "@revision"]
[compile]
compiler = "2.0/sp1p5"
flags = ["@common"]
[link]
linker = "2.0/sp1p5"
flags = []
irq_stack_size = 0
system_stack_size = 0
[checks]
own_code = ["src/*"]
names = "names.yaml"
"""
VERSION = f"""
[[version]]
name = "rev1"
title = "Farm (revision 1)"
rom = "roms/farm-rev1.nds"
rom_sha1 = "{hashlib.sha1(b'second').hexdigest()}"
dsd_config = "second/config/config.yaml"
flags = {{ revision = ["-DREVISION=1"] }}
"""
FILES = {
    "names.yaml": "functions:\n  - addr: 0x02000000\n    name: hen_feed\n",
    "src/hen.cpp": "void hen_feed() {}\n",
    "src/cow.cpp": "void cow_feed() {}\n",              # only in the second version
    **{f"{folder}/config/config.yaml": "rom_config: ../extract/config.yaml\nmain_module:\n  name: main\n"
       "  object: main.bin\n  delinks: delinks.txt\n  symbols: symbols.txt\n  relocations: relocs.txt\n"
       "autoloads: []\noverlays: []\n" for folder in ("first", "second")},
    "first/config/delinks.txt": "    .text start:0x02000000 end:0x02000010 kind:code align:4\n\n"
                                "src/hen.cpp:\n    complete\n    .text start:0x02000000 end:0x02000010\n",
    "first/config/symbols.txt": "hen_feed kind:function(arm,size=0x10) addr:0x02000000\n",
    "second/config/delinks.txt": "    .text start:0x02000000 end:0x02000020 kind:code align:4\n\n"
                                 "src/cow.cpp:\n    complete\n    .text start:0x02000000 end:0x02000010\n\n"
                                 "src/hen.cpp:\n    complete\n    .text start:0x02000010 end:0x02000020\n",
    "second/config/symbols.txt": "cow_feed kind:function(arm,size=0x10) addr:0x02000000\n"
                                 "hen_feed kind:function(arm,size=0x10) addr:0x02000010\n",
    "first/config/relocs.txt": "",
    "second/config/relocs.txt": "",
}
PROGRAMS = ("dsd", "objdiff-cli", "wibo", "mwccarm/2.0/sp1p5/mwccarm.exe", "mwccarm/2.0/sp1p5/mwldarm.exe")


class VersionsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()
        for path, text in {"kiloflop.toml": GAME + VERSION, **FILES}.items():
            self.write(path, text)
        for name in PROGRAMS:
            self.write(f"toolchain/{name}", "")
            self.write(f"toolchain/{name}.exe", "")
        subprocess.run(["git", "init", "--quiet"], cwd=self.folder, check=True)

    def write(self, path: str, text: str) -> None:
        (self.folder / path).parent.mkdir(parents=True, exist_ok=True)
        (self.folder / path).write_text(text, encoding="utf-8", newline="\n")

    def unpack(self, *folders: str) -> None:
        for folder in folders:
            self.write(f"{folder}/extract/config.yaml", "")

    def graph(self) -> str:
        write_graph(Game.load(self.folder))
        return (self.folder / "build.ninja").read_text(encoding="utf-8")

    def ninja(self, *arguments: str) -> str:
        """What ninja would do. It doesn't do it."""
        result = subprocess.run([sys.executable, "-m", "ninja", "-n", "-d", "explain", "-v", *arguments],
                                cwd=self.folder, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_a_version_can_have_another_compiler(self):
        rule = '[[exception]]\nfiles = ["src/cow.cpp"]\ncompiler = "1.2/sp3"\n'
        self.write("kiloflop.toml", GAME + rule + VERSION + 'compiler = "2.0/sp2"\n')
        first, second = Game.load(self.folder).versions
        self.assertEqual([game.compile_settings("src/hen.cpp").compiler for game in (first, second)],
                         ["2.0/sp1p5", "2.0/sp2"])
        self.assertEqual(second.compile_settings("src/cow.cpp").compiler, "1.2/sp3")

    def test_a_version_compiles_some_sources_in_another_way(self):
        self.write("libraries.toml", '[[library]]\nname = "feed"\n[[library.build]]\nfiles = ["src/c*"]\n'
                                     'original = "vendor/feed/"\ncompiler = "1.2/sp2p3"\n'
                                     'flags = ["-old", "@common", "-i", "{original}"]\n')
        rule = ('[[version.build]]\nfiles = ["src/cow.*"]\ncompiler = "1.2/sp4"\n'
                'flags = ["@common", "-i", "{original}"]\n')
        self.write("kiloflop.toml", GAME + VERSION + rule)
        first, second = Game.load(self.folder).versions
        self.assertEqual(first.compile_settings("src/cow.cpp"),
                         CompileSettings("1.2/sp2p3", ["-old", "-O4,p", "-DREVISION=0", "-i", "vendor/feed"], True))
        self.assertEqual(second.compile_settings("src/cow.cpp"),
                         CompileSettings("1.2/sp4", ["-O4,p", "-DREVISION=1", "-i", "vendor/feed"], True))
        self.assertEqual(second.compile_settings("src/hen.cpp").compiler, "2.0/sp1p5")
        self.write("kiloflop.toml", GAME + VERSION + rule.replace("cow", "goat"))
        with self.assertRaisesRegex(UserError, r"A \[\[version.build\]\] in kiloflop.toml is for src/goat"):
            write_graph(Game.load(self.folder))

    def test_what_a_version_replaces(self):
        first, second = Game.load(self.folder).versions
        self.assertEqual((first.version, first.name, first.build), ("", "farm", self.folder / "build"))
        self.assertEqual((second.version, second.name, second.build), ("rev1", "farm-rev1", self.folder / "build/rev1"))
        self.assertEqual(first.compile_settings("src/hen.cpp").flags, ["-O4,p", "-DREVISION=0"])
        self.assertEqual(second.compile_settings("src/hen.cpp").flags, ["-O4,p", "-DREVISION=1"])
        self.assertEqual(second.modules[0].delinks, self.folder / "second/config/delinks.txt")

    def test_a_wrong_table(self):
        for old, new, message in (('"rev1"', '"check"', "can't have the name \"check\""),
                                  ('"rev1"', '"../rev1"', "can't have the name"),
                                  ("{ revision", "{ revison", 'replaces the flags "revison"'),
                                  ("rom_sha1", "sha1", "has the setting `sha1`, which Kiloflop doesn't know"),
                                  ("rom_sha1", "# rom_sha1", "lacks the setting 'rom_sha1'")):
            self.write("kiloflop.toml", GAME + VERSION.replace(old, new, 1))
            with self.subTest(new), self.assertRaisesRegex(UserError, message):
                self.assertTrue(Game.load(self.folder).versions)
        self.write("kiloflop.toml", GAME + VERSION)
        with self.assertRaisesRegex(UserError, "no version rev2"):
            Game.load(self.folder, "rev2")

    def test_each_version_is_built_by_itself(self):
        self.unpack("first", "second")
        self.graph()
        plain, further = self.ninja(), self.ninja("rev1")
        self.assertIn("REVISION=0", (self.folder / "build.ninja").read_text())
        self.assertNotIn("rev1", plain)
        self.assertNotIn("cow.cpp", plain)
        self.assertIn("build/rev1/obj/src/cow.cpp.o", further)
        self.assertNotRegex(further, r"\sbuild/(?!rev1)\w")
        for step in ("place", "script", "link", "compare"):
            self.assertRegex(further, rf"kiloflop\.build\.{step} --version rev1\b")
        self.assertNotIn("rev1", self.ninja("check"))
        self.assertIn("build/rev1/farm-rev1.nds", self.ninja("rev1-rom"))
        self.assertIn("build/rev1/progress/report.json", self.ninja("rev1-progress"))
        checks = set(re.findall(r"checks\.run --version rev1 (\w+)", self.ninja("rev1-check")))
        self.assertEqual(checks, {"modules", "symbols", "addresses"})

    def test_one_version_has_the_graph_it_always_had(self):
        self.write("kiloflop.toml", GAME)
        (self.folder / "src/cow.cpp").unlink()
        for has_rom in (False, True):
            if has_rom:
                self.unpack("first")
            text = self.graph()
            self.assertNotIn("--version", text)
            self.assertNotIn("--needs-rom", text)
            self.assertNotIn("second", text)

    def test_without_the_rom_of_one(self):
        """Its names stay, and lead to the message about the ROM. The other version is whole."""
        for there, missing, target in (("first", "rev1", "rev1"), ("second", "", "rom")):
            with self.subTest(there):
                self.unpack(there)
                self.graph()
                self.assertRegex(self.ninja(target), rf"setup\.run --needs-rom {missing or '..'}(\s|$)")
                self.assertNotIn("needs-rom", self.ninja("rev1" if there == "second" else "rom"))
                (self.folder / there / "extract/config.yaml").unlink()

    def test_the_step_that_needs_a_rom(self):
        for version, name in (("rev1", "revision 1"), ("", "Farm")):
            result = subprocess.run([sys.executable, "-m", "kiloflop.setup.run", "--needs-rom", version],
                                    cwd=self.folder, capture_output=True, text=True,
                                    env={**os.environ, "PYTHONPATH": str(Path(__file__).parents[1])})
            self.assertEqual(result.returncode, 1)
            self.assertRegex(result.stdout + result.stderr, rf"(?s)There is no ROM at .*your own dump of .*{name}")

    def test_setup_knows_a_dump_by_its_hash(self):
        game = Game.load(self.folder)
        for contents, version in (("first", ""), ("second", "rev1")):
            self.write("my.nds", contents)
            self.assertEqual(version_of(game, self.folder / "my.nds").version, version)
        self.write("my.nds", "third")
        with self.assertRaisesRegex(UserError, r"(?s)none of the ROMs.*Farm\n.*Farm \(revision 1\)"):
            version_of(game, self.folder / "my.nds")

    def test_setup_with_only_the_second_rom(self):
        self.write("my.nds", "second")
        game = Game.load(self.folder)

        def unpack(program, *arguments):
            Path(arguments[-1], "config.yaml").touch()

        with (patch("kiloflop.setup.run.fetch_libraries"), patch("kiloflop.setup.run.install_programs"),
              patch("kiloflop.setup.run.write_library_sources"), patch("kiloflop.setup.run.run_program", unpack),
              contextlib.redirect_stdout(io.StringIO())):
            setup(game, self.folder / "my.nds")
        self.assertEqual((self.folder / "roms/farm-rev1.nds").read_bytes(), b"second")
        self.assertEqual([version.has_rom for version in game.versions], [False, True])
        self.assertRegex(next_step(game), "`ninja rev1` builds Farm .revision 1.*no ROM of Farm,")

    def test_a_new_name_is_for_all_versions(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rename(Game.load(self.folder), "hen_feed", "hen_eat")
        for folder in ("first", "second"):
            self.assertIn("hen_eat kind", (self.folder / folder / "config/symbols.txt").read_text())
        self.assertIn("name: hen_eat\n    aka: [hen_feed]", (self.folder / "names.yaml").read_text())
        self.assertIn("void hen_eat()", (self.folder / "src/hen.cpp").read_text())

    def test_a_name_that_only_one_version_has(self):
        """The two functions at 0x02000000 are not mixed up."""
        entry = "  - addr: 0x02000000\n    name: {}\n    version: rev1\n"
        for name, problem in (("", "has no entry for cow_feed"), ("cow_eat", "symbols.txt has cow_feed.* has cow_eat"),
                              ("cow_feed", "")):
            self.write("names.yaml", FILES["names.yaml"] + (entry.format(name) if name else ""))
            problems = names.check(Tree(Game.load(self.folder))).problems
            with self.subTest(name):
                self.assertEqual(len(problems), 1 if problem else 0)
                self.assertRegex("".join(problems), problem or "^$")
        with contextlib.redirect_stdout(io.StringIO()):
            rename(Game.load(self.folder), "cow_feed", "cow_eat")
        self.assertIn("name: cow_eat\n    aka: [cow_feed]\n    version: rev1", (self.folder / "names.yaml").read_text())
        self.write("names.yaml", FILES["names.yaml"] + "  - {name: cow_eat, addr: 0x02000000, version: rev1}\n")
        with self.assertRaisesRegex(UserError, "not in the layout that this can change"):
            rename(Game.load(self.folder), "cow_eat", "cow_feed")
        self.write("names.yaml", FILES["names.yaml"] + entry.format("cow_eat").replace("rev1", "rev2"))
        self.assertIn("entries for rev2", "".join(names.check(Tree(Game.load(self.folder))).problems))

    def test_a_source_of_the_second_version_is_in_the_game(self):
        tree = Tree(Game.load(self.folder))
        self.assertEqual(source.check(tree).problems, [])
        self.assertLessEqual({"first/config/delinks.txt", "second/config/delinks.txt"}, tree.seen)

    def test_the_table_says_what_it_is_not_about(self):
        for folder in ("build", "build/rev1"):
            for check in CHECKS:
                if folder == "build" or check.of_each_version:
                    self.write(f"{folder}/check/{check.name}.json",
                               json.dumps({"outcome": "passed", "summary": folder, "problems": []}))
        table, further = (subprocess.run([sys.executable, "-m", "kiloflop.checks.report", *arguments], cwd=self.folder,
                                         capture_output=True, text=True, check=True).stdout
                          for arguments in ((), ("--version", "rev1")))
        self.assertTrue(table.endswith("\n\nNot about rev1: `ninja rev1-check` is.\n"), table)
        self.assertEqual(further, "modules    passed   build/rev1\nsymbols    passed   build/rev1\n"
                                  "addresses  passed   build/rev1\n")


if __name__ == "__main__":
    unittest.main()
