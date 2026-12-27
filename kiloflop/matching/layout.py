"""A module's delinks.txt, to add what a source has.

An entry is a source with one range of each section. A source whose code or data isn't in one piece has several, and
from the second on their names end with the address: `chicken@0218d204.cpp`.

The order of a source's entries counts for its data. The build puts what the compiler wrote into their ranges one after
the other. So they stand in the order of their addresses, except where the compiler writes a file's texts before its
vtables and the ROM has them behind: then the texts have an entry of their own, before the one with the vtables.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

SECTION_ORDER = (".text", ".init", ".rodata", ".ctor", ".data", ".bss")


@dataclass
class Entry:
    path: str
    is_complete: bool = False
    ranges: dict[str, tuple[int, int]] = field(default_factory=dict)        # a section's name -> its start and end
    others: list[str] = field(default_factory=list)                         # lines that say something else

    @classmethod
    def read(cls, block: str) -> Entry:
        name, *lines = [line for line in block.splitlines() if line.strip()]
        entry = cls(name.rstrip()[:-1])
        for line in lines:
            if found := re.fullmatch(r"\s+(\.\S+)\s+start:0x(\w+)\s+end:0x(\w+)\s*", line):
                entry.ranges[found[1]] = int(found[2], 16), int(found[3], 16)
            elif line.strip() == "complete":
                entry.is_complete = True
            else:
                entry.others.append(line)
        return entry

    @property
    def source(self) -> str:
        return re.sub(r"@[0-9a-f]{8}(\.\w+)$", r"\1", self.path)

    @property
    def text(self) -> str:
        ranges = [f"    {name} start:0x{start:08x} end:0x{end:08x}" for name, (start, end) in self.ranges.items()]
        return "\n".join([f"{self.path}:", *(["    complete"] if self.is_complete else []), *self.others, *ranges])

    def add_section(self, section: str, start: int, end: int) -> None:
        later = SECTION_ORDER[SECTION_ORDER.index(kind_of(section)):]
        behind = {name: area for name, area in self.ranges.items() if kind_of(name) in later}
        self.ranges = {name: area for name, area in self.ranges.items() if name not in behind}
        self.ranges |= {section: (start, end), **behind}


def kind_of(section: str) -> str:
    """dsd's config can divide a module's `.rodata` into `.rodata.first` and so on."""
    return "." + section.split(".")[1]


class Layout:
    """`vtables` are the addresses of the module's."""

    def __init__(self, text: str, vtables: frozenset[int] = frozenset()):
        header, *blocks = re.split(r"^(?=\S+:\s*$)", text, flags=re.M)
        self.header, self.entries, self.vtables = header.rstrip("\n"), [Entry.read(block) for block in blocks], vtables

    @property
    def text(self) -> str:
        return "\n\n".join([self.header, *(entry.text for entry in self.entries)]) + "\n"

    def begin(self, source: str, section: str, start: int, end: int) -> None:
        """For what doesn't match yet: compared, but not built from the source."""
        self.drop_begun(source, start, end)
        self.insert(source, Entry(named_after(source, start), False), section, start, end)

    def drop_begun(self, source: str, start: int, end: int) -> None:
        """Take these addresses out of the source's entries that aren't `complete`. What is left of a range on both
        sides of them makes two entries."""
        entries = []
        for entry in self.entries:
            entries.append(entry)
            if entry.source != source or entry.is_complete:
                continue
            for section, (first, last) in list(entry.ranges.items()):
                if last <= start or end <= first:
                    continue
                del entry.ranges[section]
                if first < start:
                    entry.ranges[section] = first, start
                if end < last:
                    entries.append(Entry(named_after(source, end), False, {section: (end, last)}))
        self.entries = [entry for entry in entries if entry.ranges or entry.is_complete]

    def add(self, source: str, section: str, start: int, end: int, texts_first: bool = False) -> None:
        """For what the build takes from the source from now on. A range right beside one that is there joins it."""
        self.drop_begun(source, start, end)
        own = [entry for entry in self.entries if entry.source == source and entry.is_complete]
        apart = [entry for entry in own if texts_first and section == ".data" and self.has_vtables(entry)]
        beside = [entry for entry in own if entry not in apart and section in entry.ranges
                  and (entry.ranges[section][1] == start or entry.ranges[section][0] == end)]
        for entry in beside:
            start, end = min(start, entry.ranges[section][0]), max(end, entry.ranges[section][1])
        if beside:
            for entry in beside[1:]:                    # it filled a gap
                del entry.ranges[section]
            beside[0].ranges[section] = start, end
            self.entries = [entry for entry in self.entries if entry.ranges]
        elif own and section != ".text" and not any(section in entry.ranges for entry in self.entries
                                                    if entry.source == source):
            own[0].add_section(section, start, end)
        else:
            has_plain_name = any(entry.path == source for entry in self.entries)
            entry = Entry(named_after(source, start) if own or has_plain_name else source, True)
            self.insert(source, entry, section, start, end, apart)

    def has_vtables(self, entry: Entry) -> bool:
        start, end = entry.ranges.get(".data", (0, 0))
        return any(start <= address < end for address in self.vtables)

    def insert(self, source: str, entry: Entry, section: str, start: int, end: int, behind: list[Entry] = ()) -> None:
        """Put a new entry before the source's next one by address, and before those that belong `behind` it."""
        entry.ranges[section] = start, end
        own = [(index, each) for index, each in enumerate(self.entries) if each.source == source]
        place = min((index for index, each in own if each in behind or each.ranges.get(section, (0, 0))[0] > start),
                    default=own[-1][0] + 1 if own else len(self.entries))
        self.entries.insert(place, entry)


def named_after(source: str, address: int) -> str:
    path = PurePosixPath(source)
    return path.with_name(f"{path.stem}@{address:08x}{path.suffix}").as_posix()
