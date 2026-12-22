"""Instrument banks (.sbnk): which wave an instrument plays for a key, and how the sound starts and fades.

The file's table (see file.py) has u8 kind, u16 place and u8 0 for each instrument, or 0 for a number without one. What
is there depends on the kind:

    1 to 5   one sound      SOUND: the wave and its settings
    16       drum set       u8 lowest key, u8 highest key, and an ENTRY for each key: a kind from 1 to 5, and its sound
    17       key split      the highest keys of up to 8 regions, u8 each and 0 for none, and an ENTRY for each region

In the YAML every instrument is a row. The file may have them in another order than the table. Then `data_order` lists
their numbers in the order of the file, with any bytes between them that nothing uses. An instrument that is at the same
place as an earlier one is `{same_as: <its number>}`.
"""
from __future__ import annotations

from ..base import Codec, DataError, items_of, rows_of
from ..record import Choice, Number, Numbers, Reserved, hex_bytes, read_record, record_size, write_record
from ..yamlout import Note
from .file import TABLE_AT, read_table, write_table

SINGLE = {1: "pcm", 2: "psg", 3: "noise", 4: "direct_pcm", 5: "null"}
DRUM_SET, KEY_SPLIT = 16, 17
KINDS = {**SINGLE, DRUM_SET: "drum_set", KEY_SPLIT: "key_split"}

SOUND = (Number("wave", 2), Number("wave_archive", 2), Number("key"), Number("attack"), Number("decay"),
         Number("sustain"), Number("release"), Number("pan"))
ENTRY = (Choice("type", SINGLE), Reserved(1), *SOUND)
DRUM_KEYS = (Number("min"), Number("max"))
REGION_KEYS = (Numbers("keys", 8),)


class InstrumentBank(Codec):
    name = "sbnk"
    page = "sound_files"
    title = "Instrument bank: the instruments"

    def decode(self, data):
        version, table = read_table(data, "SBNK")
        rows, first_with, ends = [], {}, {}             # the first instrument with each word of the table, and its end
        for number, word in enumerate(table):
            if word == 0:
                row = None
            elif word in first_with:
                row = {"same_as": first_with[word]}
            else:
                first_with[word] = number
                row, ends[number] = read_instrument(data, word & 0xFF, word >> 8)
            rows.append(Note(row, str(number)))
        doc = {"format": self.name, "version": version, "instruments": rows}

        order, at = [], TABLE_AT + 4 * len(table)
        for start, number in sorted((word >> 8, number) for word, number in first_with.items()):
            if start > at:
                order.append({"unused": data[at:start].hex()})
            order.append(number)
            at = ends[number]
        if order != sorted(first_with.values()):
            doc["data_order"] = order
        return doc, {}

    def encode(self, doc, files):
        rows = items_of(doc, "instruments")
        if not all(row is None or isinstance(row, dict) for row in rows):
            raise DataError("instruments: each has to be a row, {type: pcm, ...}, or null")
        order = doc.get("data_order", [])
        if not isinstance(order, list) or not all(isinstance(part, dict) and set(part) == {"unused"} or
                                                  part in range(len(rows)) for part in order):
            raise DataError("data_order: this has to be a list of instruments' numbers and {unused: <bytes>}")
        table, parts = [0] * len(rows), bytearray()
        for part in [*order, *(number for number in range(len(rows)) if number not in order)]:
            if isinstance(part, dict):
                parts += hex_bytes(part["unused"], "data_order.unused")
            elif rows[part] is not None and "same_as" not in rows[part]:
                kind, contents = write_instrument(rows[part], f"instruments[{part}]")
                table[part] = kind | TABLE_AT + 4 * len(rows) + len(parts) << 8
                parts += contents
        for number, row in enumerate(rows):
            if row and "same_as" in row:
                if row["same_as"] not in range(len(rows)) or not table[row["same_as"]]:
                    raise DataError(f"instruments[{number}].same_as: there is no instrument {row['same_as']!r}")
                table[number] = table[row["same_as"]]
        return write_table("SBNK", doc, table, parts + bytes(-len(parts) % 4))


def read_instrument(data: bytes, kind: int, at: int) -> tuple[dict, int]:
    """The row of the instrument at `at`, and where it ends."""
    if kind in SINGLE:
        return {"type": KINDS[kind], **read_record(SOUND, data, at)}, at + record_size(SOUND)
    if kind not in KINDS:
        raise DataError(f"SBNK: there is no kind of instrument {kind}")
    keys = DRUM_KEYS if kind == DRUM_SET else REGION_KEYS
    row = read_record(keys, data, at)
    name, count = entries_of(kind, row)
    at, size = at + record_size(keys), record_size(ENTRY)
    entries = [read_record(ENTRY, data, at + size * index) for index in range(count)]
    return {"type": KINDS[kind], **row, name: entries}, at + size * count


def write_instrument(row: dict, where: str) -> tuple[int, bytes]:
    """An instrument's kind and its bytes."""
    kind = Choice("type", KINDS).write(row, where)[0]
    if kind in SINGLE:
        return kind, write_record(SOUND, row, where)
    keys = write_record(DRUM_KEYS if kind == DRUM_SET else REGION_KEYS, row, where)
    name, count = entries_of(kind, row)
    entries = list(rows_of(row, name))
    if len(entries) != count:
        raise DataError(f"{where}.{name}: there are {len(entries)} of them for {count} keys")
    return kind, keys + b"".join(write_record(ENTRY, entry, f"{where}.{place}") for place, entry in entries)


def entries_of(kind: int, row: dict) -> tuple[str, int]:
    """What the row calls the list of its sounds, and how many there are, by its keys."""
    if kind == DRUM_SET:
        return "keys", row["max"] - row["min"] + 1
    return "regions", len(row["keys"]) - row["keys"].count(0)
