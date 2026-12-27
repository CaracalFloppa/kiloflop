"""How the programs in toolchain/ are run."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kiloflop.build.compile import assemble
from kiloflop.errors import UserError
from kiloflop.tools import run_metrowerks, run_program, write_object_list

FAILS = """#!/bin/sh
echo "[INFO ] Loading ROM" >&2
echo "Error: the file 'arm7.bin' was not found:" >&2
echo "   0: ds_rom::io::read_file" >&2
exit 1
"""


class ToolsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    @unittest.skipIf(os.name == "nt", "the program is a shell script")
    def test_a_backtrace_goes_to_a_log(self):
        program = self.folder / "toolchain/dsd"
        program.parent.mkdir()
        program.write_text(FAILS)
        program.chmod(0o755)
        with self.assertRaises(UserError) as failure:
            run_program(program, "rom", "build")
        log = self.folder / "build/dsd.log"
        self.assertEqual(str(failure.exception), "`dsd rom build` failed: the file 'arm7.bin' was not found\n"
                                                 f"All that it printed is in {log}.")
        self.assertIn("0: ds_rom::io::read_file", log.read_text())

    def test_the_linkers_list(self):
        write_object_list(self.folder / "objects.txt", ["packs/0.o", "/my farm/hen.o"])
        self.assertEqual((self.folder / "objects.txt").read_text(), 'packs/0.o\n"/my farm/hen.o"\n')

    @unittest.skipIf(os.name == "nt", "the program is a shell script")
    def test_a_path_that_may_be_too_long(self):
        compiler = self.folder / "mwccarm/2.0/sp1p5/mwccarm.exe"
        compiler.parent.mkdir(parents=True)
        compiler.write_text("")
        (self.folder / "wibo").write_text("#!/bin/sh\necho hen.h cannot be opened; exit 1\n")
        (self.folder / "wibo").chmod(0o755)
        with self.assertRaisesRegex(UserError, "^hen.h cannot be opened$"):
            run_metrowerks(compiler, ["-c", "hen.cpp"], self.folder)
        with self.assertRaisesRegex(UserError, "^hen.h cannot be opened\n\nThe cause may be this path of 200 char"):
            run_metrowerks(compiler, ["-c", "o" * 200], self.folder)

    def test_bytes_from_the_rom_in_assembly(self):
        (self.folder / "rom.bin").write_bytes(bytes(range(8)))
        source, target = self.folder / "hen.s", self.folder / "build.o"
        target.with_suffix(".d").touch()                # what the assembler would write
        for line, expected in (('\t.incbin "rom.bin", 2, 0x2', "\t.byte 0x02, 0x03"),
                               ('eggs: .incbin "rom.bin", 2, 0x2', "eggs:\t.byte 0x02, 0x03")):
            source.write_text(line)
            with patch("kiloflop.build.compile.run_metrowerks"):
                assemble(self.folder, source, target, [], self.folder)
            self.assertEqual(target.with_suffix(".s").read_text(), expected)
        for line in ('\t.incbin "rom.bin"', 'eggs: .incbin "rom.bin"'):
            source.write_text(line)
            with self.assertRaisesRegex(UserError, "does not say which bytes to take: " + line.strip()):
                assemble(self.folder, source, target, [], self.folder)
        source.write_text('\t.incbin "rom.bin", 2, 7')
        with self.assertRaisesRegex(UserError, "goes past the end of the file"):
            assemble(self.folder, source, target, [], self.folder)


if __name__ == "__main__":
    unittest.main()
