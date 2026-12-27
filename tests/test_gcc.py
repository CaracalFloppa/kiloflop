"""How the original compiler's objects and linker script are rewritten for GNU ld. No compiler is needed."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from kiloflop.errors import UserError
from kiloflop.formats.elf import (
    SHF_ALLOC,
    SHF_EXECUTE,
    SHT_PROGBITS,
    Binding,
    ObjectFile,
    Relocation,
    Section,
    Symbol,
    write_object,
)
from kiloflop.gcc.compile import language_flags
from kiloflop.gcc.link import SWITCH_HELPERS, check_inline_functions, make_runtime
from kiloflop.gcc.objects import ADDRESS, ARM_BRANCH, ARM_CALL, ARM_JUMP, put_addends_in_place, write_for_gnu
from kiloflop.gcc.script import OwnObject, translate
from kiloflop.gcc.version import missing_version

CODE = SHF_ALLOC | SHF_EXECUTE

SCRIPT = """
MEMORY {
    ARM9 : ORIGIN = 0x02000000 > build/arm9.bin
    OV001 : ORIGIN = AFTER(ARM9) > build/ov001.bin
    OV002 : ORIGIN = AFTER(ARM9, OV001) > build/ov002.bin
    SPACE : ORIGIN = AFTER(ARM9, OV002)
}

SECTIONS {
    __HEAP = ADDR(SPACE);

    .ov001 : {
        ALIGNALL(4);
        OV001_TEXT_START = .;
        library.o(.text)
        farm.o(.text)
        OV001_TEXT_END = .;
        OV001_BSS_START = .;
        library.o(.bss)
        OV001_BSS_END = .;
    } > OV001

    .ov002 : {
        OV002_TEXT_END = .;
    } > OV002
}
"""


class ScriptTest(unittest.TestCase):
    def test_own_code_ends_its_module_and_libraries_keep_their_place(self):
        lines = translate(SCRIPT, {"library.o": "others/library.o"}, [OwnObject("obj/farm.o", "OV001", {})],
                          ["_Znwm"], {"hen_eat": "hen_feed"}, "Entry").splitlines()
        self.assertEqual(lines[0], "ENTRY(Entry)")
        self.assertEqual(lines[2:14], [
            "OV001 end_of_ARM9 : {",
            "OV001_TEXT_START = .;",
            '"others/library.o"(.text)',
            '"obj/farm.o"(.text .text.* .rodata .rodata.* .data .data.*)',
            ". = ALIGN(32);",
            "OV001_TEXT_END = .;",
            "}",
            "OV001_BSS (NOLOAD) : {",
            "OV001_BSS_START = .;",
            '"others/library.o"(.bss)',
            '"obj/farm.o"(.bss .bss.*)',
            ". = ALIGN(32);"])
        self.assertIn("OV002 MAX(end_of_ARM9, end_of_OV001) : {", lines)
        self.assertIn("__HEAP = MAX(end_of_ARM9, end_of_OV002);", lines)
        self.assertIn("PROVIDE(_Znwm = _Znwj);", lines)
        self.assertIn("PROVIDE(hen_eat = hen_feed);", lines)


class InlineFunctionsTest(unittest.TestCase):
    def test_overlays_must_not_share_a_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            objects = {}
            for module in ("ARM9", "OV001", "OV002"):
                code = Section(".text", SHT_PROGBITS, CODE, 4, 4, bytes(4))
                path = Path(folder, f"{module}.o")
                write_object(path, [code], [Symbol("hen_count", code, 0, binding=Binding.WEAK)], 0)
                objects[path.as_posix()] = module
            check_inline_functions(objects)
            del objects[Path(folder, "ARM9.o").as_posix()]
            with self.assertRaisesRegex(UserError, "hen_count in OV001 and OV002"):
                check_inline_functions(objects)


class FlagsTest(unittest.TestCase):
    def test_enums_and_chars_are_as_the_original_compiler_was_told(self):
        for flags, expected in ((["-char", "signed", "-enum", "int"], {"-fsigned-char", "-fno-short-enums"}),
                                (["-O4,p"], {"-funsigned-char", "-fshort-enums"}),
                                (["-enum", "min", "-enum", "int", "-char", "unsigned"],
                                 {"-funsigned-char", "-fno-short-enums"})):
            translated = language_flags("hen.cpp", flags)
            self.assertEqual({flag for flag in translated if flag.endswith(("-char", "-enums"))}, expected)
            self.assertEqual("-DKILOFLOP_OPTION_enumsalwaysint=1" in translated, "-fno-short-enums" in expected)


class RuntimeTest(unittest.TestCase):
    @unittest.skipIf(missing_version(), "needs GCC")
    def test_what_thumb_code_calls_for_a_switch_is_gcc_s_own(self):
        with tempfile.TemporaryDirectory() as folder:
            runtime = {path.name: ObjectFile.read(path) for path in make_runtime(Path(folder), with_thumb=True)}
        defined = {name: {symbol.name for symbol in made.symbols if symbol.section and symbol.is_named
                          and symbol.binding != Binding.LOCAL} for name, made in runtime.items()}
        self.assertEqual(defined["libgcc_switch.o"], set(SWITCH_HELPERS))
        self.assertEqual(defined["runtime_thumb.o"], {"__aeabi_llsr", "__aeabi_lasr", "__aeabi_llsl", "__clzsi2"})
        # The linker stops at a section that the script has no place for.
        names = {section.name for section in runtime["libgcc_switch.o"].sections}
        self.assertEqual({name for name in names if name.startswith(".debug")}, set())


class ObjectTest(unittest.TestCase):
    def test_a_relocation_has_its_addend_in_the_code(self):
        words = (0xEB000000, 0xEA000000, 0)                                     # bl gate; b gate; a pointer to gate + 8
        code = Section(".text", SHT_PROGBITS, CODE, 12, 4, b"".join(word.to_bytes(4, "little") for word in words))
        gate = Symbol("gate")
        code.relocations = [Relocation(0, ARM_BRANCH, gate, -8), Relocation(4, ARM_BRANCH, gate, -8),
                            Relocation(8, ADDRESS, gate, 8)]
        put_addends_in_place(code)
        self.assertEqual(code.data.hex(" ", 4), "feffffeb feffffea 08000000")
        self.assertEqual([relocation.type for relocation in code.relocations], [ARM_CALL, ARM_JUMP, ADDRESS])

    def test_thumb_functions_and_repeated_labels(self):
        code = Section(".text", SHT_PROGBITS, CODE, 8, 4, bytes(8))
        symbols = [Symbol("$a", code, 0, binding=Binding.LOCAL), Symbol("arm", code, 0), Symbol("arm", code, 0),
                   Symbol("$t", code, 4, binding=Binding.LOCAL), Symbol("thumb", code, 4)]
        with tempfile.TemporaryDirectory() as folder:
            write_for_gnu(ObjectFile(0, [code], symbols), Path(folder, "file.o"))
            written = ObjectFile.read(Path(folder, "file.o"))
        self.assertEqual([(symbol.name, symbol.offset) for symbol in written.symbols if symbol.is_named],
                         [("arm", 0), ("thumb", 5)])


if __name__ == "__main__":
    unittest.main()
