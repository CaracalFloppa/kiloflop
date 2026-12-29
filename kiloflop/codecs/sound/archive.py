"""The sound archive (.sdat): all sounds of a game in one file, with lists that say how each is played.

    0x00  header        "SDAT", u16 0xFEFF, u16 version, u32 file size, u16 0x40, u16 number of blocks
    0x10                u32 place and u32 size of each of the four blocks, then 16 zero bytes
    SYMB  labels        the names that the game's developers gave the entries. An archive may be without them, and then
                        has 3 blocks
    INFO  entries       eight lists, such as the sequences: which file each one is, which instruments it needs, how loud
                        it is
    FAT   file table    u32 number of files, then for each: u32 place, u32 size, 8 zero bytes
    FILE  files         u32 number of files, 4 zero bytes, then the files, each at a multiple of 32

Not every archive was packed by Nintendo's own program. In the YAML of one whose files are closer together, `alignment:
4` says at what multiples they are, and `files_header: 12` that FILE is without the zero bytes.

Each block starts with its name, 4 bytes, and its u32 size. SYMB and INFO go on in the same way. All places in them
count from the start of the block:

    0x08  u32 for each of the eight lists: where it is. Then 24 zero bytes
    0x40  the lists     each u32 number of entries, and u32 for each: where its name or its record is, or 0 for none.
                        A sequence archive has two numbers in SYMB: its name, and a list of its sequences' names

Entries refer to each other by number. In the YAML they do by label, if the other one has a label of its own. The files
are beside the YAML, each with the label of the first entry that uses it as its name.
"""
from __future__ import annotations

import struct
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import dataclass
from itertools import product

from ..base import SAFE_NAME, Codec, DataError, file_of, items_of
from ..record import (
    Bits,
    Choice,
    Flag,
    Number,
    Numbers,
    Reserved,
    align,
    bytes_at,
    read_record,
    record_size,
    u32,
    u32s,
    write_record,
)
from ..yamlout import Note
from .sequences import PLAYED_AS

SIGNATURE = b"SDAT"
HEADER = struct.Struct("<4sHHIHH8I16x")
LISTS_AT = 0x40                         # in SYMB and INFO
ALIGNMENTS = (32, 16, 8, 4)             # of the files, the usual one first
FILES_HEADERS = (16, 12)                # the size of what is in FILE before the files
NO_ENTRY = 0xFFFF


@dataclass(frozen=True)
class StreamChannels:
    """The channels that a stream player uses: their number, and room for 16, which is 0xFF where there is none."""
    name: str
    size = 17

    def read(self, raw: bytes) -> dict:
        return {self.name: list(raw[1:1 + raw[0]])}

    def write(self, row: dict, where: str) -> bytes:
        channels = row.get(self.name)
        if not isinstance(channels, list) or len(channels) >= self.size or any(
                channel not in range(16) for channel in channels):
            raise DataError(f"{where}.{self.name}: this has to be a list of up to 16 numbers from 0 to 15")
        return bytes([len(channels), *channels]).ljust(self.size, b"\xff")


# The lists, in the order of the file, and what an entry of each consists of.
ENTRIES = {
    "sequences": (Number("file", 4), *PLAYED_AS),
    "sequence_archives": (Number("file", 4),),
    "banks": (Number("file", 4), Numbers("wave_archives", 4, 2, none=NO_ENTRY)),
    "wave_archives": (Number("file", 3), Flag("single_load")),
    "players": (Number("seq_max"), Reserved(1), Bits("channels", range(16), 2), Number("heap_size", 4)),
    "groups": (),                       # u32 number of items, and a GROUP_ITEM for each: see read_entry
    "stream_players": (StreamChannels("channels"), Reserved(7)),
    "streams": (Number("file", 4), Number("volume"), Number("player_priority"), Number("player"), Flag("force_stereo"),
                Reserved(4)),
}
GROUP_ITEM = (Choice("type", {0: "sequence", 1: "bank", 2: "wave_archive", 3: "sequence_archive"}),
              # Each type is the name of a list without its s.
              Bits("load", ("sequence", "bank", "wave", "sequence_archive")), Reserved(2), Number("index", 4))
EXTENSIONS = {"sequences": "sseq", "sequence_archives": "ssar", "banks": "sbnk", "wave_archives": "swar",
              "streams": "strm"}
# The keys that refer to an entry of another list, and that list. A group's items do too, each to the list of its type.
REFERENCES = {"sequences": {"bank": "banks", "player": "players"}, "banks": {"wave_archives": "wave_archives"},
              "streams": {"player": "stream_players"}}


class SoundArchive(Codec):
    name = "sdat"
    container = True
    title = "Sound archive: the sequences, banks, wave archives and streams, by label"

    def decode(self, data):
        signature, _, version, size, header_size, _, *blocks = HEADER.unpack(bytes_at(data, 0, HEADER.size))
        labels_at, entries_at, table_at, files_at = blocks[::2]         # between them are the blocks' sizes
        if (signature, size, header_size) != (SIGNATURE, len(data), HEADER.size):
            raise DataError("sdat: this is not a sound archive")
        lists = {}
        for index, name in enumerate(ENTRIES):
            places = list_places(data, entries_at, index)
            names = [label_at(data, place) for place in list_places(data, labels_at, index)] if labels_at else []
            names += [None] * (len(places) - len(names))
            lists[name] = [{"name": label, **read_entry(name, data, place)} if place else None
                           for label, place in zip(names, places, strict=False)]
        table = [u32s(data, table_at + 12 + 16 * number, 2) for number in range(u32(data, table_at + 8))]
        file_names = names_for_files(lists, len(table))
        labels = {name: labels_of(rows) for name, rows in lists.items()} | {"files": dict(enumerate(file_names))}
        for row, key, target, _ in references(lists):
            row[key] = labels[target].get(row[key], row[key])
        return {"format": self.name, "version": version, "symbols": bool(labels_at), **packing(table, files_at),
                **{name: [Note(row, str(index)) for index, row in enumerate(rows)] for name, rows in lists.items()},
                "files": file_names}, \
            {name: data[at:at + size] for name, (at, size) in zip(file_names, table, strict=True)}

    def encode(self, doc, files):
        file_names = [str(name) for name in items_of(doc, "files")]
        if len(set(file_names)) != len(file_names):
            raise DataError("files: a name is there twice")
        lists = deepcopy({name: items_of(doc, name) for name in ENTRIES})
        for name, rows in lists.items():
            for index, row in enumerate(rows):
                if row is not None and not isinstance(row, dict):
                    raise DataError(f"{name}[{index}]: this has to be a row, {{name: ..., ...}}, or null")
        numbers = {name: {label: number for number, label in labels_of(rows).items()} for name, rows in lists.items()}
        numbers["files"] = {name: number for number, name in enumerate(file_names)}
        for row, key, target, where in references(lists):
            if isinstance(row[key], str) or target == "files":
                if row[key] not in numbers[target]:
                    raise DataError(f"{where}: there is no {row[key]} in `{target}:`, or more than one")
                row[key] = numbers[target][row[key]]

        labels = labels_block(lists) if doc.get("symbols", True) else b""
        if not labels and any(row and row.get("name") is not None for rows in lists.values() for row in rows):
            raise DataError("symbols: this is false, but there are entries with a name")
        entries = entries_block(lists)
        entries_at = align(HEADER.size + len(labels), 4)
        table_at = align(entries_at + len(entries), 4)
        files_at = table_at + 12 + 16 * len(file_names)
        alignment, header = doc.get("alignment", ALIGNMENTS[0]), doc.get("files_header", FILES_HEADERS[0])
        if alignment not in ALIGNMENTS or header not in FILES_HEADERS:
            raise DataError(f"alignment is one of {ALIGNMENTS}, and files_header one of {FILES_HEADERS}")
        table, contents = file_blocks([file_of(files, name, "files") for name in file_names], files_at, alignment,
                                      header)
        result = HEADER.pack(SIGNATURE, 0xFEFF, int(doc.get("version", 0x100)), files_at + len(contents), HEADER.size,
                             4 if labels else 3, HEADER.size if labels else 0, len(labels), entries_at, len(entries),
                             table_at, len(table), files_at, len(contents))
        for at, block in ((HEADER.size, labels), (entries_at, entries), (table_at, table), (files_at, contents)):
            result = result.ljust(at, b"\0") + block
        return result


# ------------------------------------------------------------------------------------------------------------ reading

def list_places(data: bytes, block: int, index: int) -> list[int]:
    """Where each entry of one of a block's eight lists is in the file. 0 stands for none."""
    at = block + u32(data, block + 8 + 4 * index)
    step = 2 if list(ENTRIES)[index] == "sequence_archives" and data[block:block + 4] == b"SYMB" else 1
    return [block + place if place else 0 for place in u32s(data, at + 4, step * u32(data, at))[::step]]


def label_at(data: bytes, at: int) -> str | None:
    return data[at:data.index(b"\0", at)].decode("latin-1") if at else None


def read_entry(name: str, data: bytes, at: int) -> dict:
    if name == "groups":
        return {"items": [read_record(GROUP_ITEM, data, at + 4 + record_size(GROUP_ITEM) * index)
                          for index in range(u32(data, at))]}
    return read_record(ENTRIES[name], data, at)


def packing(table: list[tuple[int, int]], files_at: int) -> dict[str, int]:
    """How the files in the FAT were packed, if not in the usual way."""
    places = [place for place, _ in table]
    for alignment, header in product(ALIGNMENTS, FILES_HEADERS):
        if places == places_for([size for _, size in table], files_at + header, alignment)[:-1]:
            usual = (alignment, header) == (ALIGNMENTS[0], FILES_HEADERS[0])
            return {} if usual else {"alignment": alignment, "files_header": header}
    return {}


def names_for_files(lists: dict[str, list], count: int) -> list[str]:
    names = {}
    for list_name, rows in lists.items():
        for index, row in enumerate(rows):
            if row and "file" in row:
                if row["file"] >= count:
                    raise DataError(f"sdat: {list_name}[{index}] uses a file that is not there")
                label = row["name"] if SAFE_NAME.fullmatch(row["name"] or "") else f"{list_name}_{index}"
                names.setdefault(row["file"], f"{label}.{EXTENSIONS[list_name]}")
    if len(set(names.values())) != len(names):
        raise DataError("sdat: two files would have the same name")
    return [names.get(number, f"file_{number}.bin") for number in range(count)]


# ------------------------------------------------------------------------------------------------- numbers and labels

def references(lists: dict[str, list]) -> Iterator[tuple[dict | list, str | int, str, str]]:
    """Every place where an entry refers to another, or to a file: what it is in, its key or index there, the list that
    it refers to, and its name for an error."""
    for list_name, rows in lists.items():
        for index, row in enumerate(rows):
            where = f"{list_name}[{index}]"
            for key, target in {"file": "files", **REFERENCES.get(list_name, {})}.items():
                if row and isinstance(row.get(key), list):
                    yield from ((row[key], place, target, f"{where}.{key}") for place in range(len(row[key])))
                elif row and key in row:
                    yield row, key, target, f"{where}.{key}"
            if list_name == "groups" and row:
                for place, item in enumerate(items_of(row, "items")):
                    if isinstance(item, dict) and "index" in item:
                        yield item, "index", f"{item.get('type')}s", f"{where}.items[{place}].index"


def labels_of(rows: list) -> dict[int, str]:
    """The label of each entry, by its number, but for those that several have."""
    names = [row.get("name") if row else None for row in rows]
    return {number: name for number, name in enumerate(names) if name is not None and names.count(name) == 1}


# ------------------------------------------------------------------------------------------------------------ writing

def labels_block(lists: dict[str, list]) -> bytes:
    if lists["sequence_archives"]:                      # it would need a label for each sequence in them
        raise DataError("sequence_archives: Kiloflop can't make an archive that has these and labels")
    strings_at = LISTS_AT + sum(4 + 4 * len(rows) for rows in lists.values())
    places, tables, strings = [], b"", b""
    for rows in lists.values():
        places.append(LISTS_AT + len(tables))
        tables += struct.pack("<I", len(rows))
        for row in rows:
            named = row and row.get("name") is not None
            tables += struct.pack("<I", strings_at + len(strings) if named else 0)
            strings += str(row["name"]).encode("latin-1", "replace") + b"\0" if named else b""
    # The size in the block counts the zeros up to the next multiple of 4. The one in the archive's header doesn't.
    size = align(strings_at + len(strings), 4)
    return struct.pack("<4sI8I24x", b"SYMB", size, *places) + tables + strings


def entries_block(lists: dict[str, list]) -> bytes:
    places, contents = [], b""
    for name, rows in lists.items():
        places.append(LISTS_AT + len(contents))
        at = places[-1] + 4 + 4 * len(rows)
        contents += struct.pack("<I", len(rows))
        records = [write_entry(name, row, f"{name}[{index}]") if row is not None else b""
                   for index, row in enumerate(rows)]
        for record in records:
            contents += struct.pack("<I", at if record else 0)
            at += len(record)
        contents += b"".join(records)
    return struct.pack("<4sI8I24x", b"INFO", LISTS_AT + len(contents), *places) + contents


def write_entry(name: str, row: dict, where: str) -> bytes:
    if name == "groups":
        items = items_of(row, "items")
        return struct.pack("<I", len(items)) + b"".join(write_record(GROUP_ITEM, item, f"{where}.items[{index}]")
                                                        for index, item in enumerate(items))
    return write_record(ENTRIES[name], row, where)


def file_blocks(files: list[bytes], start: int, alignment: int, header: int) -> tuple[bytes, bytes]:
    """FAT and FILE. FILE is at `start` in the archive."""
    *places, end = places_for([len(file) for file in files], start + header, alignment)
    table = struct.pack("<4sII", b"FAT ", 12 + 16 * len(files), len(files))
    contents = bytearray(struct.pack("<4sII", b"FILE", end - start, len(files)))
    for place, file in zip(places, files, strict=True):
        table += struct.pack("<II8x", place, len(file))
        contents += bytes(place - start - len(contents)) + file
    return table, bytes(contents.ljust(end - start, b"\0"))


def places_for(sizes: list[int], at: int, alignment: int) -> list[int]:
    """Where each file goes, the first from `at` on, and where the last one ends."""
    places = []
    for size in sizes:
        places.append(align(at, alignment))
        at = places[-1] + size
    return [*places, align(at, alignment)]
