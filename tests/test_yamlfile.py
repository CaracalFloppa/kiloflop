"""How dsd's YAML files are read and changed."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from kiloflop.build.place import write_link_config
from kiloflop.errors import UserError
from kiloflop.formats.dsd import modules_in
from kiloflop.formats.yamlfile import Tagged, read_yaml, write_yaml

# As dsd writes a long path.
FOLDED = """arm7_bin: >-
  ../../../a/long/path/arm7.bin
arm9_overlays: arm9_overlays.yaml
unknown_autoloads: []
"""
CONFIG = """rom_config: my farm/config.yaml
build_path: build
delinks_path: build
main_module:
  name: main
  object: build/arm9.bin
  hash: '1234567890123456'
  delinks: delinks.txt
  symbols: my farm/symbols.txt
  relocations: >-
    relocs.txt
autoloads:
- kind: !Unknown 2
  name: autoload_2
  object: build/autoload_2.bin
  hash: d05ea4defe536bc0
  delinks: extra/delinks.txt
  symbols: extra/symbols.txt
  relocations: extra/relocs.txt
overlays: []
"""


class YamlTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.file = self.folder / "config.yaml"

    def test_replace_a_value_on_two_lines(self):
        self.file.write_text(FOLDED)
        path = "../" * 60 + "with a space/arm7.bin"
        write_yaml(self.file, read_yaml(self.file) | {"arm7_bin": path})
        self.assertEqual(self.file.read_text(), f"arm7_bin: {path}\n" + FOLDED.split("\n", 2)[2])

    def test_values_keep_their_type(self):
        self.file.write_text(CONFIG)
        contents = read_yaml(self.file)
        self.assertEqual(contents["autoloads"][0]["kind"], Tagged("!Unknown", "2"))
        write_yaml(self.file, contents)
        self.assertIn("kind: !Unknown 2\n", self.file.read_text())
        self.assertIn("hash: '1234567890123456'\n", self.file.read_text())
        self.assertEqual(read_yaml(self.file), contents)

    def test_a_merge_that_is_not_finished(self):
        self.file.write_text("<<<<<<< ours\nname: main\n=======\nname: other\n")
        with self.assertRaisesRegex(UserError, "config.yaml is not a YAML file that dsd writes(.|\n)*finish the merge"):
            read_yaml(self.file)

    def test_the_config_of_a_link_in_another_folder(self):
        self.file.write_text(CONFIG)
        (self.folder / "extra").mkdir()
        for path in ("delinks.txt", "extra/delinks.txt"):
            (self.folder / path).write_text("    .text start:0x02000000 end:0x02000004\n")
        modules = modules_in(read_yaml(self.file), self.file.parent)
        self.assertEqual([module.name for module in modules], ["main", "autoload_2"])
        self.assertEqual(modules[0].relocations, self.folder / "relocs.txt")
        link = self.folder / "my mods/link/config"
        write_link_config(SimpleNamespace(modules=modules, dsd_config=self.file), [], link)
        config = read_yaml(link / "config.yaml")
        self.assertEqual(config["rom_config"], "../../../my farm/config.yaml")
        self.assertEqual(config["main_module"]["object"], "../build/arm9.bin")
        self.assertEqual(config["main_module"]["symbols"], "../../../my farm/symbols.txt")
        self.assertEqual(config["autoloads"][0]["delinks"], "autoload_2.delinks.txt")
        self.assertEqual(config["autoloads"][0]["relocations"], "../../../extra/relocs.txt")


if __name__ == "__main__":
    unittest.main()
