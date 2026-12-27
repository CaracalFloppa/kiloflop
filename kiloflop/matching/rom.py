"""The original game as the commands of `kiloflop match` see it: the bytes of its modules, what is at each address, and
what refers to what. All of it comes from the unpacked ROM and dsd's text files, so nothing has to be built first."""
from __future__ import annotations

import re
import struct
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass

from kiloflop.build.compare import original_binary, readable
from kiloflop.errors import UserError
from kiloflop.formats.dsd import DsdSymbol, read_delinks, read_references, read_symbols
from kiloflop.game import Game

Address = tuple[str, int]               # a module and an address in it: two overlays can have the same addresses
NEAR_A_NAME = 0x100                     # bytes
SHOWN = 12                              # how many names to list in an error


@dataclass(frozen=True)
class Function:
    module: str
    address: int
    size: int
    symbol: str                         # its name in symbols.txt, as the compiler writes it
    is_thumb: bool
    source: str | None                  # the source that has it
    is_open: bool                       # the game is still built with the ROM's copy

    @property
    def place(self) -> Address:
        return self.module, self.address

    @property
    def name(self) -> str:
        return readable(self.symbol)

    @property
    def typed(self) -> str:
        """Its address, as the commands take it."""
        return f"{'' if self.module == 'main' else f'{self.module}:'}0x{self.address:08x}"

    @property
    def end(self) -> int:
        return self.address + self.size

    @property
    def where(self) -> str:
        """For the lists: the source that has it, if any."""
        if self.source is None:
            return "in no source"
        return f"begun in {self.source}" if self.is_open else self.source


class Rom:
    def __init__(self, game: Game):
        if not game.has_rom:
            raise UserError("There is no unpacked ROM to look at.",
                            f"Run `kiloflop setup PATH` with the path of your own dump of {game.title}.")
        self.game = game
        self.modules = {module.name: module for module in game.modules}
        self.sections, self.files, self.contents, self.base = {}, {}, {}, {}
        self.functions: dict[Address, Function] = {}
        self.names: dict[Address, str] = {}
        self.references: dict[Address, Address] = {}            # a place that has an address or a call -> what it means
        self.users: dict[Address, set[Address]] = defaultdict(set)      # the other way round, by function if it is one
        self.data_users: dict[Address, set[Address]] = defaultdict(set)     # the same, without the calls
        for name, module in self.modules.items():
            self.sections[name], self.files[name] = read_delinks(module.delinks)
            self.contents[name] = original_binary(game, module).read_bytes()
            self.base[name] = min((area.start for area in self.sections[name]), default=0)
            self.read_symbols(name, read_symbols(module.symbols))
        self.starts = {name: sorted(address for module, address in self.functions if module == name)
                       for name in self.modules}
        self.part_of: dict[Address, Address] = {}               # a place inside a table -> the table, by relocs.txt
        for name, module in self.modules.items():
            for reference in read_references(module.relocations):
                place, target = (name, reference.address), self.target(name, reference.target, reference.modules)
                user = self.function_at(place)
                self.references[place] = target
                if reference.distance and target not in self.names:
                    self.part_of[target] = target[0], target[1] - reference.distance
                self.users[target].add(user.place if user else place)
                if reference.kind == "load":
                    self.data_users[target].add(user.place if user else place)
        known = {*self.names, *self.data_users} - self.part_of.keys()
        self.marks = {name: sorted({address for module, address in known if module == name}) for name in self.modules}

    def read_symbols(self, module: str, symbols: list[DsdSymbol]) -> None:
        sources = sorted((area.start, area.end, file.source, file.complete) for file in self.files[module]
                         for area in file.ranges if area.section in (".text", ".init"))
        starts = [start for start, *_ in sources]
        for symbol in symbols:
            place = module, symbol.address
            if not symbol.is_label or place not in self.names:
                self.names[place] = symbol.name
            if symbol.is_function and symbol.size and not symbol.is_label:
                index = bisect_right(starts, symbol.address) - 1
                _, end, source, complete = sources[index] if index >= 0 else (0, 0, None, False)
                if symbol.address >= end:
                    source, complete = None, False
                self.functions[place] = Function(module, symbol.address, symbol.size, symbol.name, symbol.is_thumb,
                                                 source, not complete)

    def target(self, module: str, address: int, modules: tuple[str, ...]) -> Address:
        """dsd lists several overlays when any of them could be meant. Then the module's own address comes first."""
        if module in modules or not modules:
            return module, address
        return next((each for each in modules if (each, address) in self.names), modules[0]), address

    def function_at(self, place: Address) -> Function | None:
        module, address = place
        index = bisect_right(self.starts[module], address) - 1
        if index < 0:
            return None
        function = self.functions[module, self.starts[module][index]]
        return function if address < function.end else None

    def section(self, place: Address) -> str:
        """`.rodata`, also where dsd's config divides it into `.rodata.first` and so on."""
        name = self.section_name(place)
        return "." + name.split(".")[1] if name else ""

    def section_name(self, place: Address) -> str:
        """The section as delinks.txt calls it."""
        module, address = place
        return next((area.section for area in self.sections.get(module, ()) if area.start <= address < area.end), "")

    def vtables(self, module: str) -> frozenset[int]:
        return frozenset(place[1] for place in self.names if place[0] == module and self.is_vtable(place))

    def data_source(self, place: Address) -> str | None:
        """The source that the build takes this data from."""
        module, address = place
        return next((file.source for file in self.files[module] for area in file.ranges if file.complete
                     and area.section not in (".text", ".init") and area.start <= address < area.end), None)

    def section_end(self, place: Address) -> int:
        module, address = place
        return next((area.end for area in self.sections[module] if area.start <= address < area.end), address)

    def next_mark(self, place: Address) -> int:
        """Where the next thing begins that has a name, or that something refers to."""
        module, address = place
        marks = self.marks[module]
        index = bisect_right(marks, address)
        end = self.section_end(place)
        return min(marks[index], end) if index < len(marks) else end

    def bytes(self, place: Address, size: int) -> bytes:
        """Fewer than `size` where the module's file ends, as it does before .bss."""
        module, address = place
        start = address - self.base[module]
        return self.contents[module][start:start + size] if start >= 0 else b""

    def word(self, place: Address) -> int:
        contents = self.bytes(place, 4)
        return struct.unpack("<I", contents)[0] if len(contents) == 4 else 0

    def text(self, place: Address) -> bytes:
        start = place[1] - self.base[place[0]]
        end = self.contents[place[0]].find(b"\0", start)
        return self.contents[place[0]][start:end if end >= 0 else None]

    def is_text(self, place: Address, others_are: bool = False) -> bool:
        """Whether a text is there: characters up to a zero, from a multiple of 4 on and behind another zero. A short
        one with letters that aren't ASCII, such as "Ete" with its accents, is only sure when the `others_are` texts
        that stand in the same table."""
        module, address = place
        if self.section(place) not in (".data", ".rodata") or address % 4 or place in self.references:
            return False
        if self.bytes((module, address - 1), 1) not in (b"\0", b"") and (module, address - 4) not in self.references:
            return False
        text = self.text(place)
        if any((module, inside) in self.references for inside in range(address, address + len(text) + 1, 4)):
            return False
        if others_are and not text:
            return True
        characters = sum(byte >= 0x20 or byte == 0x0A for byte in text)
        is_sure = others_are or len(text) > 3 or all(0x20 <= byte < 0x7F for byte in text)
        return characters > 0.8 * len(text) and is_sure

    def is_vtable(self, place: Address) -> bool:
        """A class's table of virtual functions, which the compiler makes: a name says so, or two zeros before the
        first function."""
        module, address = place
        if any(self.names.get((module, start), "").startswith("_ZTV") for start in (address, address - 8)):
            return True
        return self.references.get(place) in self.functions and self.bytes((module, address - 8), 8) == bytes(8)

    def name(self, place: Address) -> str:
        """`hen_names + 4` for a place a short way behind one that has a name, and the bare address for any other."""
        module, address = place
        for start in range(address, address - NEAR_A_NAME, -1):
            if (module, start) in self.names:
                name = readable(self.names[module, start])
                return name if start == address else f"{name} + {hexadecimal(address - start)}"
        return f"0x{address:08x}"

    def declared_name(self, place: Address) -> str:
        """What a source can call the thing at this place: its name, without what the compiler put behind that, or the
        one that dsd would make up."""
        found = re.match(r"[A-Za-z_][\w:]*", readable(self.names.get(place, "")))
        return found[0] if found else automatic_name("data", place)

    def find(self, wanted: str, source: str = "") -> Function:
        """The function that the user means: 0x0218d204, ov002:0x0218d204, its name or a part of it. One that
        another source than `source` has is only meant if there is no other."""
        if typed := re.fullmatch(r"(?:(\w+):)?0x([0-9a-fA-F]+)", wanted):
            address = int(typed[2], 16)
            found = [self.function_at((module, address)) for module in self.modules if typed[1] in (None, module)]
            found = [function for function in found if function]
            found = [function for function in found if function.address == address] or found
        else:
            everything = list(self.functions.values())
            near = [each for each in everything if source and each.source in (None, source)]
            for functions in (near, everything):
                found = [each for each in functions if wanted in (each.symbol, each.name)]
                found = found or [each for each in functions if wanted in each.name or wanted in each.symbol]
                if found:
                    break
        if len(found) == 1:
            return found[0]
        if not found:
            raise UserError(f"The game has no function {wanted}.",
                            "Write its name as in symbols.txt or in the source, or its address: 0x0218d204.")
        lines = [f"  {function.module}:0x{function.address:08x}  {function.name}" for function in found[:SHOWN]]
        more = [f"  and {len(found) - SHOWN} more"] if len(found) > SHOWN else []
        raise UserError(f"{len(found)} functions could be {wanted}. Write the address of the one you mean:",
                        "\n".join(lines + more))


def automatic_name(kind: str, place: Address) -> str:
    """What dsd calls a function or data without a name."""
    module, address = place
    return f"{kind}_{'' if module in ('main', 'itcm', 'dtcm') else f'{module}_'}{address:08x}"


def hexadecimal(number: int) -> str:
    """As people write it in code: small numbers as they are, larger ones as 0x1234."""
    return str(number) if -256 < number < 256 else f"-{-number:#x}" if number < 0 else f"{number:#x}"


def literal(text: bytes) -> str:
    """A text as C++ writes it. What isn't ASCII, such as the letters of a game's own font, is written in octal."""
    escaped = {0x0A: "\\n", 0x22: '\\"', 0x5C: "\\\\"}
    characters = (escaped.get(byte) or (chr(byte) if 0x20 <= byte < 0x7F else f"\\{byte:03o}") for byte in text)
    return f'"{"".join(characters)}"'
