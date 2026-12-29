"""How the original compiler's objects and linker script are rewritten for GNU ld. No compiler is needed."""
from __future__ import annotations

import shutil
import subprocess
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
from kiloflop.gcc.compile import TARGET, gcc_flags, language_flags
from kiloflop.gcc.link import (
    FLAGS,
    SWITCH_HELPERS,
    assemble,
    check_constructors,
    check_inline_functions,
    make_runtime,
    run_gnu,
)
from kiloflop.gcc.objects import ADDRESS, ARM_BRANCH, ARM_CALL, ARM_JUMP, put_addends_in_place, write_for_gnu
from kiloflop.gcc.script import OwnObject, own_object, translate
from kiloflop.gcc.version import GCC, LINKER, missing_version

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


# Two of the game's own sources whose variables have constructors, and a library's between them. An overlay has a list,
# too.
CONSTRUCTORS = """
 ARM9 : ORIGIN = 0x02000000
 OV001 : ORIGIN = AFTER(ARM9)
SECTIONS {
 .arm9 : {
ARM9_TEXT_START = .;
ARM9_TEXT_END = .;
ARM9_CTOR_START = .;
heap.o(.ctor)
library.o(.ctor)
apples.o(.ctor)
WRITEW(0);
ARM9_CTOR_END = .;
} > ARM9
 .ov001 : {
OV001_TEXT_START = .;
OV001_TEXT_END = .;
OV001_CTOR_START = .;
pond.o(.ctor)
barn.o(.ctor)
WRITEW(0);
OV001_CTOR_END = .;
} > OV001
}"""


class ConstructorsTest(unittest.TestCase):
    """By path, `apples` comes before `heap`, and `barn` before `pond`. The original has them the other way round."""

    def own(self, folder: str = "obj") -> list[OwnObject]:
        def one(name: str, module: str, address: int) -> OwnObject:
            return own_object(f"{folder}/{name}.o", {"objects": [{
                "object": f"src/farm/{name}.o", "module": module, "symbols": [],
                "ranges": [{"kind": ".ctor", "linked_as": ".ctor", "start": address, "end": address + 4}]}]})
        return [one("apples", "main", 0x02000108), one("barn", "ov001", 0x02000204), one("heap", "main", 0x02000100),
                one("pond", "ov001", 0x02000200), OwnObject(f"{folder}/added.o", "ARM9", {})]

    def test_the_list_keeps_the_original_s_order(self):
        lines = translate(CONSTRUCTORS, {"library.o": "others/library.o"}, self.own(), [], {}, "Entry").splitlines()
        self.assertEqual([line for line in lines if line.startswith("KEEP")], [
            'KEEP("obj/heap.o"(.init_array .init_array.*))',
            'KEEP("others/library.o"(.ctor))',
            'KEEP("obj/apples.o"(.init_array .init_array.*))',
            'KEEP("obj/added.o"(.init_array .init_array.*))',
            'KEEP("obj/pond.o"(.init_array .init_array.*))',
            'KEEP("obj/barn.o"(.init_array .init_array.*))'])

    @unittest.skipIf(missing_version(), "needs GCC for the DS")
    def test_the_linked_program_is_checked(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            own = self.own(folder.as_posix())
            for each in own:
                stem = Path(each.path).stem
                source = folder / f"{stem}.cpp"
                source.write_text(f"extern int start; int {stem} = start;\n", encoding="utf-8")
                run_gnu([GCC, *gcc_flags(source.name, ["-lang", "c++"]), "-c", source.as_posix(), "-o", each.path])

            def link(script: str) -> None:
                text = translate(script, {}, own, [], {}, "heap")
                (folder / "game.ld").write_text(f"{text}\nstart = 0x02000000;\n", encoding="utf-8")
                run_gnu([LINKER, *(flag for flag in FLAGS if not flag.startswith("--orphan")), "-T",
                         (folder / "game.ld").as_posix(), *(each.path for each in own), "-o",
                         (folder / "game.elf").as_posix()])
                check_constructors(ObjectFile.read(folder / "game.elf"), own)

            link(CONSTRUCTORS)
            with self.assertRaisesRegex(UserError, "barn.o makes its variables too early: .* in OV001"):
                link(CONSTRUCTORS.replace("pond.o(.ctor)\nbarn.o(.ctor)", "barn.o(.ctor)\npond.o(.ctor)"))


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
            runtime = {path.name: ObjectFile.read(path) for path in make_runtime(Path(folder), True)}
        defined = {name: {symbol.name for symbol in made.symbols if symbol.section and symbol.is_named
                          and symbol.binding != Binding.LOCAL} for name, made in runtime.items()}
        self.assertEqual(defined["libgcc_switch.o"], set(SWITCH_HELPERS))
        self.assertEqual(defined["runtime_thumb.o"], {"__aeabi_llsr", "__aeabi_lasr", "__aeabi_llsl", "__clzsi2"})
        # The linker stops at a section that the script has no place for.
        names = {section.name for section in runtime["libgcc_switch.o"].sections}
        self.assertEqual({name for name in names if name.startswith(".debug")}, set())

    @unittest.skipIf(missing_version(), "needs GCC")
    def test_only_what_a_game_uses_has_to_be_in_its_library(self):
        self.link_with_library("bool _start(float a, float b) { return a >= b; }", "_fleq")
        self.link_with_library("float _start(long long eggs) { return eggs; }", "_ll_sto_f")
        self.link_with_library("float _start(unsigned long long eggs) { return eggs; }", "_ll_uto_f")
        with self.assertRaisesRegex(UserError, "nothing defines\n  _dleq$"):
            self.link_with_library("bool _start(double a, double b) { return a >= b; }", "_fleq")

    def link_with_library(self, code: str, *library: str) -> None:
        """Link one function as a whole game, with a library that has only the functions of these names."""
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            game, others = folder / "game.cpp", folder / "library.cpp"
            game.write_text(f'extern "C" {code}', encoding="utf-8")
            others.write_text("".join(f'extern "C" void {each}() {{}}\n' for each in library), encoding="utf-8")
            for source in (game, others):
                run_gnu([GCC, *gcc_flags(source.name, ["-lang", "c++"]), "-c", source.as_posix(), "-o",
                         source.with_suffix(".o").as_posix()])
            objects = [game.with_suffix(".o"), others.with_suffix(".o"), *make_runtime(folder, False)]
            own = [OwnObject(path.as_posix(), "ARM9", {}) for path in objects]
            script = " ARM9 : ORIGIN = 0x02000000\nSECTIONS {\n .arm9 : {\nARM9_TEXT_END = .;\n} > ARM9\n}"
            (folder / "game.ld").write_text(translate(script, {}, own, [], {}, "_start"), encoding="utf-8")
            run_gnu([LINKER, *FLAGS, "-T", (folder / "game.ld").as_posix(), *(path.as_posix() for path in objects),
                     "-o", (folder / "game.elf").as_posix()])


# Copies in every way that a call can ask for, and compares with a loop over the bytes. The areas are pages between
# two that can't be touched, so that a byte read or written too far ends the program. It ends with the number of the
# check that failed, or with 0.
GAMES_COPY = """
int real_calls;
extern "C" void *memcpy(void *target, const void *source, unsigned size)
{
    real_calls++;
    for (volatile unsigned i = 0; i < size; i = i + 1)
        ((char *)target)[i] = ((const char *)source)[i];
    return target;
}
"""
COPY_TEST = """
typedef unsigned char u8;
extern "C" void *memcpy(void *target, const void *source, unsigned size);
extern int real_calls;
static int system_call(int number, int a, int b, int c, int d, int e, int f)
{
    register int r7 asm("r7") = number;
    register int r0 asm("r0") = a;
    register int r1 asm("r1") = b;
    register int r2 asm("r2") = c;
    register int r3 asm("r3") = d;
    register int r4 asm("r4") = e;
    register int r5 asm("r5") = f;
    asm volatile("svc 0" : "+r"(r0) : "r"(r7), "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5) : "memory");
    return r0;
}
static void check(bool is_right, int number)
{
    if (!is_right)
        system_call(1, number, 0, 0, 0, 0, 0);
}
static const int PAGE = 4096;
static u8 *page_at(unsigned address)
{
    int all = system_call(192, address - PAGE, 3 * PAGE, 0, 0x32, -1, 0);   /* mmap: private, fixed, no access */
    check(all == (int)address - PAGE, 1);
    check(system_call(125, address, PAGE, 3, 0, 0, 0) == 0, 1);             /* mprotect: read and write */
    return (u8 *)address;
}
static void compare(u8 *to_page, int to, u8 *from_page, int from, int size, bool is_ours)
{
    static u8 expected[PAGE];
    for (int i = 0; i < PAGE; i++) {
        to_page[i] = 0;
        from_page[i] = i * 37 + (i >> 8);
    }
    for (int i = 0; i < PAGE; i++)
        expected[i] = to_page[i];
    const u8 *source = to_page == from_page ? expected : from_page;     /* so that it changes on the way */
    for (volatile int i = 0; i < size; i = i + 1)
        expected[to + i] = source[from + i];
    real_calls = 0;
    check(memcpy(to_page + to, from_page + from, size) == to_page + to, 2);
    check(real_calls == !is_ours, 3);
    for (int i = 0; i < PAGE; i++)
        check(to_page[i] == expected[i], 4);
}
extern "C" void _start()
{
    u8 *a = page_at(0x02200000), *b = page_at(0x02300000), *registers = page_at(0x04000000);
    for (int size = 0; size <= 100; size++) {
        for (int ends = 0; ends < 4; ends++) {          /* each at its page's start or end */
            for (int gaps = 0; gaps < 16; gaps++) {
                int to = ends & 2 ? PAGE - size - gaps / 4 : gaps / 4;
                int from = ends & 1 ? PAGE - size - gaps % 4 : gaps % 4;
                compare(b, to, a, from, size, ((to | from) & 3) == 0);
            }
        }
        for (int distance = -72; distance <= 72; distance += 4)
            compare(a, 512 + distance, a, 512, size, distance < 0 || distance >= size);
        compare(registers, 0, a, 0, size, false);
        compare(a, 0, registers, 0, size, false);
    }
    system_call(1, 0, 0, 0, 0, 0, 0);
}
"""


class CopyTest(unittest.TestCase):
    @unittest.skipIf(missing_version() or not shutil.which("qemu-arm"), "needs GCC and qemu-arm")
    def test_it_copies_as_a_loop_over_the_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            game, test, program = Path(folder, "game.cpp"), Path(folder, "test.cpp"), Path(folder, "test")
            game.write_text(GAMES_COPY, encoding="utf-8")
            test.write_text(COPY_TEST, encoding="utf-8")
            copy = assemble("runtime_copy.s", Path(folder))
            subprocess.run([GCC, *TARGET, "-O1", "-fno-tree-loop-distribute-patterns", "-fno-exceptions", "-nostdlib",
                            "-Wl,--wrap=memcpy,-Ttext=0x02000000", game, test, copy, "-o", program], check=True)
            self.assertEqual(subprocess.run(["qemu-arm", program], cwd=folder).returncode, 0)


NO_MEMORY = """
static int made;
struct Hen {
    static void *operator new(unsigned int size);
    Hen() { made++; }
};
__attribute__((noinline)) void *Hen::operator new(unsigned int) { return 0; }
extern "C" void _start()
{
    new Hen;
    register int result asm("r0") = made;
    register int call asm("r7") = 1;
    asm volatile("svc 0" : : "r"(result), "r"(call));
}
"""


class NewTest(unittest.TestCase):
    @unittest.skipIf(missing_version() or not shutil.which("qemu-arm"), "needs GCC and qemu-arm")
    def test_without_memory_no_constructor_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            source, program = Path(folder, "hen.cpp"), Path(folder, "hen")
            source.write_text(NO_MEMORY, encoding="utf-8")
            flags = gcc_flags("hen.cpp", ["-lang", "c++"])
            subprocess.run([GCC, *flags, "-nostdlib", "-Wl,-Ttext=0x02000000", source, "-o", program], check=True)
            self.assertEqual(subprocess.run(["qemu-arm", program], cwd=folder).returncode, 0)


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
