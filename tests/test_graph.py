"""What makes ninja run a step again, and how a game's config is read. No compiler or ROM is needed."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from kiloflop.build.compile import write_header_list
from kiloflop.errors import UserError
from kiloflop.game import CompileRule, Game, settings_for
from kiloflop.graph import NinjaFile, add_gcc, check_count_only, quote, step_code

GAME = """
[game]
name = "farm"
title = "Farm"
rom = "farm.nds"
rom_sha1 = "0beec7b5ea3f0fdbc95d0dd47f3c5bc275da8a33"
dsd_config = "config.yaml"
[flags]
common = ["-O4,p"]
[compile]
compiler = "2.0/sp1p5"
flags = {flags}
[link]
linker = "2.0/sp1p5"
flags = []
irq_stack_size = 0x400
system_stack_size = 0
"""

# Stands in for the compiler. A program and not a line for the shell: on Windows ninja starts its commands without one.
COMPILE = """
import shutil
from pathlib import Path
shutil.copy("listed.d", "file.d")
Path("file.o").touch()
with open("log", "a") as log:
    log.write("run\\n")
"""


class HeaderTest(unittest.TestCase):
    def test_a_changed_header_compiles_its_source_again(self):
        """The list of headers goes through ninja's own reader, spaces in a name included."""
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            header = folder / "my header.h"
            for path in (header, folder / "file.c"):
                path.write_text("")
            write_header_list(folder / "listed.d", Path("file.o"), [header.as_posix()])
            (folder / "compile.py").write_text(COMPILE)
            ninja = NinjaFile()
            ninja.rule("compile", [quote(sys.executable), "compile.py"], "Compile", depfile="file.d", deps="gcc")
            ninja.edge(["file.o"], "compile", ["file.c"])
            (folder / "build.ninja").write_text("\n".join(ninja.lines) + "\n")

            runs = []
            for change in (None, None, header):
                if change:
                    time.sleep(0.02)
                    change.write_text("int changed;")
                subprocess.run([sys.executable, "-m", "ninja"], cwd=folder, check=True, capture_output=True)
                runs.append((folder / "log").read_text().count("run"))
            self.assertEqual(runs, [1, 1, 2])


class StepCodeTest(unittest.TestCase):
    def test_a_step_depends_on_all_the_code_it_imports(self):
        code = {path.rpartition("/kiloflop/")[2] for path in step_code("build/script.py")}
        self.assertLessEqual({"build/script.py", "tools.py", "formats/dsd.py", "files.py", "errors.py"}, code)
        self.assertNotIn("build/fit.py", code)


def load_game(folder: str, flags: str = '["@common"]') -> Game:
    Path(folder, "kiloflop.toml").write_text(GAME.format(flags=flags))
    return Game.load(Path(folder))


class GccTest(unittest.TestCase):
    def test_the_rom_waits_for_the_program_of_the_second_cpu(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "config.yaml").write_text("rom_config: extract/config.yaml\n")
            ninja = NinjaFile()
            add_gcc(ninja, load_game(folder), [], [], ["build/arm7/arm7.bin"])
        edge = next(line for line in ninja.lines if line.startswith("build build/farm-gcc.nds:"))
        self.assertIn(" build/arm7/arm7.bin ", edge)


class ConfigTest(unittest.TestCase):
    def test_a_game_that_dsd_has_not_described(self):
        with tempfile.TemporaryDirectory() as folder:
            game = load_game(folder)
            for look in (lambda: game.has_rom, lambda: game.modules):
                with self.assertRaisesRegex(UserError, "(?s)config.yaml does not exist: .*docs/start.md"):
                    look()

    def test_a_long_path_that_dsd_folds(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "config.yaml").write_text("rom_config: >-\n  ../my games/extract/config.yaml\nbuild_path: b\n")
            self.assertEqual(load_game(folder).unpacked_rom, Path(folder).resolve().parent / "my games" / "extract")

    def test_a_folder_with_a_second_name(self):
        """Windows has short names, such as RUNNER~1. A link stands for one here."""
        with tempfile.TemporaryDirectory() as folder:
            real, link = Path(folder).resolve() / "a farm of mine", Path(folder, "AFARMO~1")
            real.mkdir()
            try:
                link.symlink_to(real, target_is_directory=True)
            except OSError:
                self.skipTest("Windows makes links only for some users")
            game = load_game(link)
            self.assertEqual(game.root, real)
            for path in (real / "src/hen.cpp", link / "src/hen.cpp"):
                self.assertEqual(game.path_inside(path), "src/hen.cpp")
            with self.assertRaisesRegex(UserError, "is not inside"):
                game.path_inside(Path(folder, "hen.cpp"))

    def test_the_wrong_rom(self):
        with tempfile.TemporaryDirectory() as folder:
            game = load_game(folder)
            with self.assertRaisesRegex(UserError, "There is no ROM at .*farm.nds"):
                game.read_rom()
            game.rom.write_bytes(b"bar")
            with self.assertRaisesRegex(UserError, "not the ROM this project was made from"):
                game.read_rom()
            game.rom.write_bytes(b"foo")
            self.assertEqual(game.read_rom(), b"foo")

    def test_flags_that_do_not_exist(self):
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(UserError, '"@comon" are used'):
            load_game(folder, '["@comon"]')

    def test_settings_that_say_nothing(self):
        mistakes = {
            '[checks]\nown_cod = ["src/farm/*"]': r"\[checks\] in kiloflop.toml has the setting `own_cod`",
            '[checks]\nown_code = "src/farm/*"': r"`own_code` in \[checks\] in kiloflop.toml is not a list",
            '[mods]\nmemory_to_spare = "1000"': r"`memory_to_spare` in \[mods\] in kiloflop.toml is not a number",
            '[[exception]]\nfiles = ["a.c"]\nflag = []': r"\[\[exception\]\] in kiloflop.toml has the setting `flag`",
            '[exception]\nfiles = ["a.c"]': r"(?s)`exception` in kiloflop.toml is not a table.*\[\[exception\]\]",
            '[check]\n': "kiloflop.toml has the setting `check`",
        }
        for text, message in mistakes.items():
            with self.subTest(text), tempfile.TemporaryDirectory() as folder:
                Path(folder, "kiloflop.toml").write_text(GAME.format(flags="[]") + text)
                with self.assertRaisesRegex(UserError, message):
                    Game.load(Path(folder))

    def test_checks_that_can_only_be_counted(self):
        for name, message in (("lnt", "there is no such check"), ("modules", "whether the code is the game's")):
            with self.assertRaisesRegex(UserError, message):
                check_count_only(SimpleNamespace(checks=SimpleNamespace(count_only=(name,))))
        check_count_only(SimpleNamespace(checks=SimpleNamespace(count_only=("lint", "docs"))))

    def test_later_rules_win(self):
        rules = (CompileRule(("*",), "2.0/sp1p5", ("-O4,p",)),
                 CompileRule(("src/lib/*",), "1.2/sp3", ("-O3", "-i", "{original}"), original="vendor/sdk/",
                             drop_unused=True),
                 CompileRule(("src/lib/os/clock.c",), extra_flags=("-thumb",)))
        self.assertEqual(settings_for("src/farm.cpp", rules).flags, ["-O4,p"])
        settings = settings_for("src/lib/os/clock.c", rules)
        self.assertEqual(settings.compiler, "1.2/sp3")
        self.assertEqual(settings.flags, ["-O3", "-i", "vendor/sdk/os", "-thumb"])
        self.assertTrue(settings.drop_unused)


if __name__ == "__main__":
    unittest.main()
