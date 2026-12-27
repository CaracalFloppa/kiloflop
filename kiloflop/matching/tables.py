"""`kiloflop match data FUNCTION`: the tables and texts that a function reads, as C++.

A function can only match when its source has them too, in the ROM's order. They come out in that order, with types that
follow from how all of the game's code reads them: pointers.py. An address in a table becomes the text or the name of
what is there. What the code doesn't say is a guess, and stands under "Not sure".

When you give two functions, it is about all from the first to the second. Then it also lists what stands between their
data and is nobody else's.

A header with constants of its own puts a copy of them into each source that includes it, and code reaches the source's
tables from there, by their distance. `[[match.header_data]]` in kiloflop.toml says what such a copy looks like.
"""
from __future__ import annotations

import struct
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field

from kiloflop.errors import UserError
from kiloflop.formats.dsd import Range
from kiloflop.game import GAME_FILE, read_toml
from kiloflop.matching.pointers import LOADS, Access, Reader
from kiloflop.matching.rom import Address, Function, Rom, hexadecimal, literal

SIZES = {**dict(LOADS.values()), "u32": 4, "const char *": 4, "const void *": 4}
DATA = (".rodata", ".data")
UNSEEN_ARRAY = 16                       # bytes from which on a thing is rather an array than one struct


@dataclass(frozen=True)
class HeaderData:
    """One copy of a header's constants."""
    module: str
    start: int
    end: int
    header: str


@dataclass
class Table:
    module: str
    section: str
    start: int
    end: int
    step: int                           # bytes of an entry
    fields: dict[int, str]              # the type of each member, by its place in an entry
    notes: list[str]
    is_local: bool                      # a function copies it into a variable of its own

    @property
    def place(self) -> Address:
        return self.module, self.start

    def has_texts_at(self, address: int) -> bool:
        return self.fields.get((address - self.start) % self.step) == "const char *"


@dataclass
class Found:
    """All data of some functions."""
    tables: list[Table] = field(default_factory=list)
    texts: list[Address] = field(default_factory=list)
    headers: list[HeaderData] = field(default_factory=list)
    elsewhere: list[tuple[Address, str]] = field(default_factory=list)      # what another source has, and why it has it

    def ranges(self, rom: Rom) -> list[Range]:
        """What a source with all of this takes up. Two pieces with nothing between them are one."""
        areas = [(table.start, table.end, rom.section_name(table.place)) for table in self.tables]
        areas += [(text, text + len(rom.text((module, text))) + 1, rom.section_name((module, text)))
                  for module, text in self.texts]
        areas += [(copy.start, copy.end, rom.section_name((copy.module, copy.start))) for copy in self.headers]
        joined: list[Range] = []
        for start, end, section in sorted(areas):
            end = end + 3 & ~3
            if joined and joined[-1].section == section and joined[-1].end >= start:
                joined[-1] = Range(section, joined[-1].start, max(end, joined[-1].end))
            else:
                joined.append(Range(section, start, end))
        return joined

    def free_ranges(self, rom: Rom, module: str, source: str = "") -> list[Range]:
        """What of it no source has yet. An entry of the given `source` that isn't `complete` doesn't count."""
        taken = sorted((area.start, area.end) for file in rom.files[module]
                       if file.complete or file.source != source for area in file.ranges)
        free = []
        for area in self.ranges(rom):
            start = area.start
            for other_start, other_end in taken:
                if other_end <= start or area.end <= other_start:
                    continue
                if start < other_start:
                    free.append(Range(area.section, start, other_start))
                start = other_end
            if start < area.end:
                free.append(Range(area.section, start, area.end))
        return free


class Finder:
    def __init__(self, rom: Rom):
        self.rom = rom
        self.headers = header_copies(rom)
        self.reader = Reader(rom, {(copy.module, copy.start): copy.end for copy in self.headers})

    def find(self, functions: list[Function]) -> Found:
        """The data of functions of one module."""
        places = {function.place for function in functions}
        module = functions[0].module
        found, waiting = Found(), set()
        for function in functions:
            self.reader.read(function)
            targets = {self.rom.references[module, place] for place in range(function.address, function.end, 2)
                       if (module, place) in self.rom.references}
            waiting |= {target for target in targets
                        if self.rom.section(target) in DATA and not self.rom.is_vtable(target)}
        waiting |= {place for place, users in self.reader.reached.items() if users & places}
        waiting = {self.rom.part_of.get(place, place) for place in waiting}
        if len(functions) > 1:
            waiting |= self.between(module, waiting, places)
        own, is_open = {function.source for function in functions}, any(function.is_open for function in functions)
        for place in sorted(waiting):
            if place[0] != module:
                found.elsewhere.append((place, f"in {place[0]}, another module"))
            elif copy := self.header_copy(place):
                found.headers += [copy] if copy not in found.headers else []
            elif is_open and (source := self.rom.data_source(place)):
                found.elsewhere.append((place, f"in {source}"))
            elif source := self.owner(place, own):
                found.elsewhere.append((place, f"which {source} uses as well"))
            elif self.rom.is_text(place) and not self.is_number(place):
                found.texts.append(place)
            elif not any(table.module == place[0] and table.start <= place[1] < table.end for table in found.tables):
                table = self.table(place)
                found.tables.append(table)
                found.texts += [target for address in range(table.start, table.end, 4)
                                if (target := self.rom.references.get((module, address))) and target[0] == module
                                and (table.has_texts_at(address) or self.rom.is_text(target))]
        found.texts = sorted(set(found.texts))
        return found

    def is_number(self, place: Address) -> bool:
        """82 is the text "R" as well. The code loads all of it, and a text byte by byte."""
        if len(self.rom.text(place)) > 3:
            return False
        self.read_users(place)
        uses = self.reader.uses[place]
        return bool(uses.reads) and not uses.passed_to and all(access.size > 1 for access in uses.reads)

    def between(self, module: str, known: set[Address], functions: set[Address]) -> set[Address]:
        """What stands between the first and the last of each section, unless other functions use it."""
        found, marks = set(), self.rom.marks[module]
        for section in DATA:
            here = [place[1] for place in known if place[0] == module and self.rom.section(place) == section]
            for mark in marks[bisect_left(marks, min(here)):bisect_right(marks, max(here))] if here else ():
                users = {user for user in self.rom.data_users[module, mark] if user in self.rom.functions}
                if users <= functions and not self.rom.is_vtable((module, mark)):
                    found.add((module, mark))
        return found

    def owner(self, place: Address, own: set[str | None]) -> str | None:
        """Another source whose functions use this very address, while the data itself is in no source yet. Each file
        has copies of its own of texts and private tables, so this is a variable that one source defines and the others
        declare."""
        users = [self.rom.functions[user] for user in self.rom.data_users[place] if user in self.rom.functions]
        return next((user.source for user in sorted(users, key=lambda user: user.place)
                     if user.source and user.source not in own), None)

    def header_copy(self, place: Address) -> HeaderData | None:
        module, address = place
        return next((copy for copy in self.headers if copy.module == module and copy.start <= address < copy.end), None)

    def next_mark(self, place: Address) -> int:
        """Where the next thing starts."""
        module, address = place
        return min([self.rom.next_mark(place),
                    *(copy.start for copy in self.headers if copy.module == module and copy.start > address)])

    def read_users(self, place: Address) -> None:
        for user in list(self.rom.data_users[place]):
            if user in self.rom.functions:
                self.reader.read(self.rom.functions[user])

    def table(self, place: Address) -> Table:
        """The table that starts at this address, with the type of its entries."""
        module, start = place
        self.read_users(place)
        uses, notes = self.reader.uses[place], []
        steps = {access.step for access in uses.reads if access.step}
        widest = max((access.size for access in uses.reads), default=1)
        step = min((step for step in steps if step >= widest), default=0)
        end = self.next_mark(place)
        reads = [(access.offset, access) for access in uses.reads]
        while end - start < step and self.rom.data_users.get((module, end)) and not self.header_copy((module, end)):
            self.read_users((module, end))              # an address inside the first entry is a member of it
            reads += [(end - start + access.offset, access) for access in self.reader.uses[module, end].reads]
            end = self.next_mark((module, end))
        for inside in [part for part, whole in self.rom.part_of.items() if whole == place and part[1] < end]:
            self.read_users(inside)
            reads += [(inside[1] - start + access.offset, access) for access in self.reader.uses[inside].reads]
        if len(steps) > 1:
            notes.append(f"read with the steps {sorted(steps)}: a larger one can be a table of tables")
        size, is_one = end - start, not step
        if is_one:
            several = len({offset for offset, _ in reads}) > 1
            width = max((access.size for _, access in reads), default=1 if start % 4 else 4)
            step = size if several or uses.copied_by else width
            if not reads and not uses.copied_by:
                receivers = f", which goes to {', '.join(sorted(uses.passed_to))}" if uses.passed_to else ""
                notes.append(f"nothing is seen to read it{receivers}")
        step = min(step, size) or size
        fields = member_types(reads, step, notes)
        if is_one and step == size > UNSEEN_ARRAY and not self.has_address(module, start, end):
            types = set(fields.values())
            fields = {0: types.pop() if len(types) == 1 else widest_type(0, size)}
            step = SIZES[fields[0]]
            if types or not reads:
                notes.append(f"that it is an array of {fields[0]} is a guess")
        elif is_one and all((module, address) in self.rom.references for address in range(start, end, 4)):
            fields, step = {}, 4
        count, spare = divmod(size, step)
        if spare:
            notes.append(f"{spare} bytes are left after {count} entries of {step}" + (
                "" if any(self.rom.bytes((module, end - spare), spare)) else ", all of them zero"))
        fields = self.with_unread(place, step, count, fields, notes)
        limits = {limit for limit in uses.limits if 1 < limit < 0x1000}
        if count > 1 and count not in limits and any(limit < count for limit in limits):
            notes.append(f"{count} entries fit, but a number near it is compared with {sorted(limits)}")
        if count > 1 and step < 4 and not any(self.rom.bytes((module, end - step), step)):
            notes.append("the zeros at the end can be there to fill up a word")
        is_local = bool(uses.copied_by - {access.function for access in uses.reads if access.step})
        return Table(module, self.rom.section(place), start, end, step, fields, notes, is_local)

    def has_address(self, module: str, start: int, end: int) -> bool:
        return any((module, address) in self.rom.references for address in range(start, end, 4))

    def with_unread(self, place: Address, step: int, count: int, fields: dict[int, str], notes: list[str]
                    ) -> dict[int, str]:
        """Give a type to the members that hold addresses, and to those that nothing reads."""
        module, start = place
        full, offset, unread = {}, 0, []
        while offset < step:
            entries = [(module, start + index * step + offset) for index in range(max(count, 1))]
            targets = {self.rom.references[entry] for entry in entries if entry in self.rom.references}
            if targets and offset % 4 == 0:
                sure = sum(map(self.rom.is_text, targets))
                are_texts = all(self.rom.is_text(target, others_are=2 * sure > len(targets)) for target in targets)
                full[offset] = "const char *" if are_texts else "const void *"
                if full[offset] == "const void *":
                    names = ", ".join(self.rom.name(target) for target in sorted(targets)[:4])
                    notes.append(f"the member at +{offset:#x} holds addresses of other things: {names}")
            elif offset in fields:
                full[offset] = fields[offset]
            else:
                room = min((other for other in fields if other > offset), default=step) - offset
                full[offset] = widest_type(offset, room)
                unread.append(offset)
            offset += SIZES[full[offset]]
        if unread and fields:
            notes.append("nothing is seen to read " + ", ".join(f"+{offset:#x}" for offset in unread))
        return full


def header_copies(rom: Rom) -> list[HeaderData]:
    copies = []
    for table in read_toml(rom.game.root / GAME_FILE).get("match", {}).get("header_data", ()):
        if not {"header", "words"} <= table.keys():
            raise UserError(f"A [[match.header_data]] in {GAME_FILE} needs a `header` and its `words`.",
                            "Kiloflop's docs/matching.md describes them.")
        try:
            pattern = struct.pack(f"<{len(table['words'])}I", *table["words"])
        except (struct.error, TypeError):
            raise UserError(f"The `words` of {table['header']} in {GAME_FILE} have to be numbers from 0 to 0xffffffff.",
                            "Write a negative one as the ROM has it: 0xffffffff for -1.") from None
        for module, contents in rom.contents.items():
            place = contents.find(pattern)
            while place >= 0:
                start = rom.base[module] + place
                if start % 4 == 0:
                    copies.append(HeaderData(module, start, start + len(pattern), table["header"]))
                place = contents.find(pattern, place + 1)
    return sorted(copies, key=lambda copy: (copy.module, copy.start))


def member_types(reads: list[tuple[int, Access]], step: int, notes: list[str]) -> dict[int, str]:
    fields: dict[int, str] = {}
    for offset, access in reads:
        offset %= step
        if fields.setdefault(offset, access.type) != access.type:
            notes.append(f"+{offset:#x} is read as {fields[offset]} and as {access.type}")
            fields[offset] = max(fields[offset], access.type, key=SIZES.__getitem__)
    return fields


def widest_type(offset: int, room: int) -> str:
    """For what nothing says more about: the largest number that fits in."""
    return "u32" if offset % 4 == 0 and room % 4 == 0 else "u16" if offset % 2 == 0 and room % 2 == 0 else "u8"


class Writer:
    """Writes tables as C++. Entries of the same shape share a struct."""

    def __init__(self, rom: Rom):
        self.rom = rom
        self.structs: dict[tuple, str] = {}

    def lines(self, table: Table) -> list[str]:
        lines, kind = [], table.fields[0]
        if len(table.fields) > 1:
            shape = table.step, tuple(sorted(table.fields.items()))
            if shape not in self.structs:
                self.structs[shape] = f"Entry{len(self.structs) + 1}"
                members = [f"    {joined(kind)}unk_{offset:x};" for offset, kind in sorted(table.fields.items())]
                lines += [f"struct {self.structs[shape]} {{", *members, "};"]
            kind = self.structs[shape]
        entries = range(table.start, table.end - table.step + 1, table.step)
        rows = [self.entry(table, start) for start in entries]
        name = "x" if table.is_local else self.rom.declared_name(table.place)
        if table.section == ".rodata" and not table.is_local:
            kind = f"{kind}const" if kind.endswith("*") else f"const {kind}"
        count = f"[{len(rows)}]" if len(rows) > 1 else ""
        lines.append(f"{joined(kind)}{name}{count} = {{" if count else f"{joined(kind)}{name} = {rows[0]};")
        if count:
            lines += [f"    {row}," for row in (rows if len(table.fields) > 1 or kind.startswith("const char") else
                                                rows_of_numbers(rows))] + ["};"]
        return lines

    def entry(self, table: Table, start: int) -> str:
        values = [self.value((table.module, start + offset), kind) for offset, kind in sorted(table.fields.items())]
        return values[0] if len(values) == 1 else "{" + ", ".join(values) + "}"

    def value(self, place: Address, kind: str) -> str:
        if kind.endswith("*"):
            target = self.rom.references.get(place)
            if target is None:
                return hexadecimal(self.rom.word(place)) if self.rom.word(place) else "NULL"
            is_text = kind == "const char *" or self.rom.is_text(target)
            return literal(self.rom.text(target)) if is_text else f"&{self.rom.name(target)}"
        return str(int.from_bytes(self.rom.bytes(place, SIZES[kind]), "little", signed=kind[0] == "s"))


def joined(kind: str) -> str:
    return kind if kind.endswith("*") else f"{kind} "


def rows_of_numbers(rows: list[str]) -> list[str]:
    return [", ".join(rows[start:start + 12]) for start in range(0, len(rows), 12)]


def functions_between(rom: Rom, first: Function, last: Function | None) -> list[Function]:
    if last is None:
        return [first]
    if first.module != last.module or first.address > last.address:
        raise UserError(f"{last.name} is not behind {first.name} in the same module.")
    return [rom.functions[first.module, start] for start in rom.starts[first.module]
            if first.address <= start <= last.address]


def show_data(rom: Rom, first: Function, last: Function | None) -> str:
    found = Finder(rom).find(functions_between(rom, first, last))
    lines, writer, in_tables = [], Writer(rom), set()
    for copy in found.headers:
        lines += [f'#include "{copy.header}"     // its constants are at 0x{copy.start:08x}', ""]
    for table in found.tables:
        purpose = ": the first value of a local variable" if table.is_local else ""
        lines += [f"// 0x{table.start:08x}, {table.section}{purpose}", *writer.lines(table), ""]
        in_tables |= {rom.references.get((table.module, address)) for address in range(table.start, table.end, 4)}
    if texts := [text for text in found.texts if text not in in_tables]:
        lines += ["// The texts, in the ROM's order",
                  *(f"//   0x{text[1]:08x}  {literal(rom.text(text))}" for text in texts), ""]
    if notes := [(table, note) for table in found.tables for note in table.notes]:
        lines += ["// Not sure:", *(f"//   {rom.name(table.place)}: {note}" for table, note in notes), ""]
    if found.elsewhere:
        lines += ["// Only declare these, unless it is in your source:",
                  *(f"//   {rom.name(place)}, {where}" for place, where in found.elsewhere), ""]
    if ranges := found.ranges(rom):
        lines += ["// For delinks.txt, when the source has all of this:",
                  *(f"//     {area.section} start:0x{area.start:08x} end:0x{area.end:08x}" for area in ranges)]
    return "\n".join(lines).rstrip() or f"{first.name} reads no data of its own."
