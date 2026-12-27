"""What setup does with downloads, with folders that are there already, and with a library's files."""
from __future__ import annotations

import contextlib
import io
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from kiloflop.checks import libraries
from kiloflop.checks.tree import Tree
from kiloflop.errors import UserError
from kiloflop.game import Game, Library
from kiloflop.setup.folders import is_current, new_folder
from kiloflop.setup.libraries import fetch
from kiloflop.setup.programs import install_archive, install_file, install_programs, sha256
from kiloflop.setup.run import setup
from kiloflop.setup.sources import Recipe, read_recipes, recipe_steps, record_library_file, with_recipe

PROGRAM = {"name": "tool", "version": "1.0"}


class DownloadTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.server = self.folder / "server"
        self.server.write_bytes(b"the tool")

    def test_a_good_download(self):
        install_file(PROGRAM, {"url": self.server.as_uri(), "sha256": sha256(self.server)}, self.folder / "tool")
        self.assertEqual((self.folder / "tool").read_bytes(), b"the tool")

    def test_a_changed_download_leaves_nothing_behind(self):
        with self.assertRaisesRegex(UserError, "not the file it should be"):
            install_file(PROGRAM, {"url": self.server.as_uri(), "sha256": "0" * 64}, self.folder / "tool")
        self.assertEqual(list(self.folder.iterdir()), [self.server])

    def test_no_connection(self):
        with self.assertRaisesRegex(UserError, "(?s)Could not download.*Check your connection"):
            install_file(PROGRAM, {"url": self.server.as_uri() + "2", "sha256": ""}, self.folder / "tool")

    def test_an_archive(self):
        with zipfile.ZipFile(self.server, "w") as archive:
            archive.writestr("tool/2.0/tool.exe", "program")
            archive.writestr("other/readme.txt", "not needed")
        digest = sha256(self.server)
        install_archive(PROGRAM, {"url": self.server.as_uri(), "sha256": digest}, self.folder / "tool")
        self.assertEqual((self.folder / "tool/2.0/tool.exe").read_text(), "program")
        self.assertTrue(is_current(self.folder / "tool", digest))
        self.assertEqual(sorted(path.name for path in (self.folder / "tool").iterdir()), [".kiloflop", "2.0"])

    def test_windows_without_downloads(self):
        """On Windows on ARM people get the programs themselves, but not wibo: Windows runs the compilers."""
        (self.folder / "objdiff-cli.exe").touch()
        with (patch("platform.system", return_value="Windows"), patch("platform.machine", return_value="ARM64"),
              patch("kiloflop.setup.programs.install_archive")):
            with self.assertRaisesRegex(UserError, "can't download dsd for Windows on ARM64"):
                install_programs(self.folder)
            (self.folder / "dsd.exe").touch()
            install_programs(self.folder)


GAME_FILES = {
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
""",
    "libraries.toml": """
[[library]]
name = "sdk"
repository = "https://example.com/sdk"
commit = "1234"
sources = "recipes.txt"
""",
    "vendor/sdk/.kiloflop": "1234\n",
    "vendor/sdk/tick.c": "one();\ntwo();\nthree();\n",
}


class GameTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        for path, text in GAME_FILES.items():
            (self.folder / path).parent.mkdir(parents=True, exist_ok=True)
            (self.folder / path).write_text(text, encoding="utf-8", newline="\n")
        self.game = Game.load(self.folder)

    def record(self, path: str) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            record_library_file(self.game, self.folder / path, self.folder / "vendor/sdk/tick.c")

    def test_a_file_with_the_line_ends_of_windows(self):
        file = self.folder / "tick.c"
        for contents, steps in ((b"one();\r\ntwo();\r\nours();\r\n", ["= 1-2", "+ ours();"]),
                                (b"one();\r\ntwo();\r\nthree();\r\n", [])):
            file.write_bytes(contents)
            self.record("tick.c")
            self.assertEqual(file.read_bytes(), contents.replace(b"\r\n", b"\n"))
            self.assertEqual(read_recipes(self.folder / "recipes.txt"), [Recipe("tick.c", "tick.c", steps)])
            self.assertEqual(libraries.check(Tree(self.game)).problems, [])

    def test_an_exact_copy_keeps_its_line_ends(self):
        for path in ("tick.c", "vendor/sdk/tick.c"):
            (self.folder / path).write_bytes(b"one();\r\n")
        self.record("tick.c")
        self.assertEqual((self.folder / "tick.c").read_bytes(), b"one();\r\n")

    def test_a_library_file_that_is_not_there(self):
        with self.assertRaisesRegex(UserError, "^typo.c does not exist"):
            self.record("typo.c")

    def test_a_rom_and_without_rom(self):
        with self.assertRaisesRegex(UserError, "--without-rom makes no use of a ROM, and you named my.nds"):
            setup(self.game, Path("my.nds"), without_rom=True)


class FetchTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.repository = self.folder / "repository"
        self.repository.mkdir()
        (self.repository / "header.py").write_text("import sys\nsys.exit('no such version')\n")
        self.git("init", "--quiet")
        self.git("add", ".")
        self.git("-c", "user.name=farm", "-c", "user.email=farm@example.com", "commit", "--quiet", "-m", "one")

    def git(self, *arguments: str) -> str:
        return subprocess.run(["git", *arguments], cwd=self.repository, check=True, capture_output=True,
                              text=True).stdout.strip()

    def fetch(self, repository: str, *generate: str) -> None:
        library = Library("sdk", repository, self.git("rev-parse", "HEAD"), "", (), generate, None)
        with contextlib.redirect_stdout(io.StringIO()):
            fetch(library, self.folder / "sdk")

    def test_what_failed(self):
        with self.assertRaisesRegex(UserError, "(?s)Could not fetch sdk from .*gone:.*Check your connection"):
            self.fetch(self.folder.as_uri() + "/gone")
        with self.assertRaises(UserError) as failure:
            self.fetch(self.repository.as_uri(), "header.py")
        self.assertRegex(str(failure.exception), "^The script of sdk that writes a header failed:\nno such version\n"
                                                 "`generate` in libraries.toml")


class FolderTest(unittest.TestCase):
    def test_a_folder_is_complete_or_not_there(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name, "library")
            with self.assertRaises(KeyboardInterrupt), new_folder(folder, "1") as new:
                (new / "half").touch()
                raise KeyboardInterrupt
            self.assertFalse(folder.exists())
            folder.mkdir()                              # an empty folder is in nobody's way
            for version in ("1", "2"):
                with new_folder(folder, version) as new:
                    (new / f"file{version}").touch()
            self.assertTrue(is_current(folder, "2"))
            self.assertFalse((folder / "file1").exists())

    def test_a_folder_of_the_user_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as name:
            Path(name, "notes.txt").touch()
            with self.assertRaisesRegex(UserError, "in the way"), new_folder(Path(name), "1"):
                pass
            self.assertTrue(Path(name, "notes.txt").exists())


class RecipeTest(unittest.TestCase):
    ORIGINAL = b"int first(void)\r\n{\r\n    return first_value;\r\n}\r\n\r\nint second(void)\r\n{\r\n}"

    def test_recipes_give_back_the_file_they_were_written_for(self):
        files = {
            "a copy": self.ORIGINAL,
            "other line ends": self.ORIGINAL.replace(b"\r\n", b"\n"),
            "a new line, with a letter of no encoding": b"int first(void)\n{\n\n    \x85\xa9();  \n}\n",
            "functions in another order": b"int second(void)\n{\n}\n\nint first(void)\n{\n    return first_value;\n}\n",
            "another indentation": b"int first(void)\n{\n\t\treturn first_value;\n}\n",
            "nothing in common": b"void third(void);\n",
        }
        with tempfile.TemporaryDirectory() as name:
            written = [Recipe(path, "lib/two.c", recipe_steps(self.ORIGINAL, contents))
                       for path, contents in files.items()]
            path = Path(name, "library.txt")
            path.write_bytes("\n".join(recipe.text() for recipe in written).encode("latin-1"))
            read = read_recipes(path)
        self.assertEqual({recipe.path: recipe.make(self.ORIGINAL) for recipe in read}, files)
        self.assertEqual(read[0].steps, [])
        self.assertEqual(read[3].steps, ["= 6-8", "+", "= 1-4"])
        self.assertIn("= 3 indent 2 tabs", read[4].steps)

    def test_a_step_that_says_nothing(self):
        for step in ("=1-2", "= 2 - 3", "= 3-2", "= 0", "= 9", "= 7-9", "= 1-3 indent 1 tabs", "+int x;", "\\", "& 2"):
            with self.subTest(step), self.assertRaisesRegex(UserError, "The recipe for ours.c has `"):
                Recipe("ours.c", "lib/two.c", ["= 1", step, "= 2"]).make(self.ORIGINAL)

    def test_a_file_of_recipes_that_starts_in_the_middle(self):
        with tempfile.TemporaryDirectory() as name:
            Path(name, "library.txt").write_text("  from lib/two.c\n")
            with self.assertRaisesRegex(UserError, "The path of the game's file comes first"):
                read_recipes(Path(name, "library.txt"))

    def test_a_new_recipe_leaves_the_others_and_the_comments_alone(self):
        text = "# The library.\n\nb.c\n  from b.c\n\n# Why d.c is odd.\nd.c\n  from d.c\n  = 1\n"
        recipes = {path: Recipe(path, path, ["= 2", "+"]) for path in ("a.c", "c.c", "d.c", "e.c")}
        self.assertEqual(with_recipe("", recipes["a.c"]), recipes["a.c"].text())
        for new, before in (("a.c", "b.c\n"), ("c.c", "# Why")):
            expected = text.replace(before, f"{new}\n  from {new}\n  = 2\n  +\n\n{before}", 1)
            self.assertEqual(with_recipe(text, recipes[new]), expected)
        self.assertEqual(with_recipe(text, recipes["d.c"]), text.replace("  = 1\n", "  = 2\n  +\n"))
        self.assertEqual(with_recipe(text, recipes["e.c"]), text + "\ne.c\n  from e.c\n  = 2\n  +\n")

    def test_a_file_can_have_lines_of_a_second_library(self):
        second = b"void not_wanted(void);\nint third(void)\n{\n    return third_value;\n}\n"
        contents = b"int first(void)\n{\n    return first_value;\n}\n\nint third(void)\n{\n    return third_value;\n}\n"
        recipe = Recipe("ours.c", "lib/two.c", recipe_steps(self.ORIGINAL, contents, second), "other/three.c")
        self.assertEqual(recipe.steps, ["= 1-5", "& 2-5"])
        self.assertEqual(recipe.make(self.ORIGINAL, second), contents)
        with tempfile.TemporaryDirectory() as name:
            path = Path(name, "library.txt")
            path.write_text(recipe.text(), encoding="latin-1")
            self.assertEqual(read_recipes(path), [recipe])


if __name__ == "__main__":
    unittest.main()
