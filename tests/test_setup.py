"""What setup does with downloads, with folders that are there already, and with a library's files."""
from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from kiloflop.errors import UserError
from kiloflop.setup.folders import is_current, new_folder
from kiloflop.setup.programs import install_archive, install_file, sha256
from kiloflop.setup.sources import Recipe, read_recipes, recipe_steps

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
