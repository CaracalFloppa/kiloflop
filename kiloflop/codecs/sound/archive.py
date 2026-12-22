"""The sound archive (.sdat) and the sound files in it, as the SDK's sound library reads them (NitroSystem
nnsys/snd/sndarc.h, NitroSDK nitro/snd/common/*.h). The archive decodes to its tables, each entry by its label (the
archive's own symbol names), and its files as files:
`.sseq` sequences, `.sbnk` instrument banks, `.swar` wave archives, `.strm` streams.

The archive, NNSSndArcHeader:
    0x00  SNDBinaryFileHeader   "SDAT", 0xFEFF, version, file size, header size 0x40, 4 blocks
    0x10  {u32 offset, u32 size} of the SYMB, INFO, FAT and FILE blocks, then 16 zero bytes
SYMB (NNSSndArcSymbol): the block header, the offsets of 8 lists (sequences, sequence archives, banks, wave
    archives, players, groups, stream players, streams), 24 zero bytes; each list a u32 count and a name offset
    per entry (0: none; a sequence archive's entry is {name offset, offset of its sequences' list}); the names,
    NUL-terminated, in list order. The block ends after the last name; the next starts at a 4-byte boundary.
INFO (NNSSndArcInfo): the same 8 lists of entry offsets (0: an empty slot), each list followed by its entries.
FAT (NNSSndArcFat): a u32 count, then {u32 offset, u32 size, 8 zero bytes} a file.
FILE: the block header, a u32 count, 4 zero bytes, the files each at a 32-byte boundary (zero bytes between), zeros
    to a 32-byte boundary at the end.

A file is named after the first entry that uses it (`SPRING.sseq`); `files:` lists them in the FAT's order (their
file ids). Decode refuses an archive that is laid out otherwise."""

from __future__ import annotations

import struct

from ..base import SAFE_NAME, Codec, DataError, items_of
from ..yamlout import Note
from .header import align, reserved, u32

SIGNATURE = b"SDAT"
HEADER_SIZE = 0x40
LISTS = ("sequences", "sequence_archives", "banks", "wave_archives", "players", "groups", "stream_players",
         "streams")
EXTENSIONS = {"sequences": "sseq", "sequence_archives": "ssar", "banks": "sbnk", "wave_archives": "swar",
              "streams": "strm"}
SND_TYPES = ["sequence", "bank", "wave_archive", "sequence_archive"]  # NNSSndArcSndType, a group item's type
LOAD_FLAGS = ["sequence", "bank", "wave", "sequence_archive"]  # NNS_SND_ARC_LOAD_*: a group item's loadFlag bits


def cstring(data: bytes, at: int) -> str:
    end = data.index(b"\0", at)
    return data[at:end].decode("latin-1")


class SoundArchive(Codec):
    name = "sdat"
    container = True
    title = "Sound archive: the sequences, banks, wave archives and streams, by label"

    # --- decode ---------------------------------------------------------------------------------------------------

    def decode(self, data):
        if data[:4] != SIGNATURE or len(data) < HEADER_SIZE:
            raise DataError("sdat: not a sound archive")
        sig, bom, version, size, hsize, nblocks = struct.unpack_from("<4sHHIHH", data, 0)
        if bom != 0xFEFF or size != len(data) or hsize != HEADER_SIZE or nblocks not in (3, 4) or \
                data[0x30:0x40].strip(b"\0"):
            raise DataError("sdat: an archive header Kiloflop does not lay out")
        symb, symb_size, info, _, fat, _, file_block, _ = struct.unpack_from("<8I", data, 0x10)
        if (nblocks == 3) != (symb == symb_size == 0):
            raise DataError("sdat: the block count and the symbol block disagree")
        names = self.symbols(data, symb) if symb else [[] for _ in LISTS]
        info_lists = struct.unpack_from("<8I", data, info + 8)
        fat_count = u32(data, fat + 8)
        fat_entries = [struct.unpack_from("<4I", data, fat + 12 + 16 * i) for i in range(fat_count)]
        if any(a or b for _o, _s, a, b in fat_entries):
            raise DataError("sdat: a FAT entry with a memory address")
        file_names: list[str | None] = [None] * fat_count
        doc: dict = {"format": self.name, "version": version, "symbols": bool(symb)}
        entries: dict[str, list] = {}
        for k, list_name in enumerate(LISTS):
            at = info + info_lists[k]
            count = u32(data, at)
            offs = struct.unpack_from(f"<{count}I", data, at + 4)
            rows = []
            for i, off in enumerate(offs):
                if off == 0:
                    rows.append(None)
                    continue
                row = {"name": names[k][i] if i < len(names[k]) else None}
                row.update(self.entry(list_name, data, info + off))
                rows.append(row)
            entries[list_name] = rows
        # Name each file after the first entry that uses it.
        for list_name in LISTS:
            for i, row in enumerate(entries[list_name]):
                if row is None or "file_id" not in row:
                    continue
                fid = row.pop("file_id")
                if fid >= fat_count:
                    raise DataError(f"sdat: {list_name}[{i}] uses file {fid} of {fat_count}")
                if file_names[fid] is None:
                    label = row["name"] if row["name"] and SAFE_NAME.fullmatch(row["name"]) else f"{list_name}_{i}"
                    file_names[fid] = f"{label}.{EXTENSIONS[list_name]}"
                entries[list_name][i] = {"name": row.pop("name"), "file": file_names[fid], **row}
        name_references(entries)
        for fid, n in enumerate(file_names):
            if n is None:
                file_names[fid] = f"file_{fid}.bin"
        if len(set(file_names)) != len(file_names):
            raise DataError("sdat: two files take one name")
        doc.update({k: [Note(r, str(i)) for i, r in enumerate(rows)] for k, rows in entries.items()})
        doc["files"] = file_names
        files = {file_names[i]: data[o:o + s] for i, (o, s, _a, _b) in enumerate(fat_entries)}
        return doc, files

    @staticmethod
    def symbols(data: bytes, symb: int) -> list[list[str | None]]:
        lists = struct.unpack_from("<8I", data, symb + 8)
        out = []
        for k, off in enumerate(lists):
            at = symb + off
            count = u32(data, at)
            row = []
            for i in range(count):
                if k == 1:  # a sequence archive: {name, its sequences' list}
                    name_off = u32(data, at + 4 + 8 * i)
                else:
                    name_off = u32(data, at + 4 + 4 * i)
                row.append(cstring(data, symb + name_off) if name_off else None)
            out.append(row)
        return out

    def entry(self, list_name: str, data: bytes, at: int) -> dict:
        if list_name == "sequences":  # NNSSndArcSeqInfo: fileId, NNSSndSeqParam
            fid, bank, volume, cprio, pprio, player = struct.unpack_from("<IHBBBB", data, at)
            return {"file_id": fid, "bank": bank, "volume": volume, "channel_priority": cprio,
                    "player_priority": pprio, "player": player, **reserved(data[at + 10:at + 12])}
        if list_name == "sequence_archives":
            return {"file_id": u32(data, at)}
        if list_name == "banks":  # NNSSndArcBankInfo
            fid, *waves = struct.unpack_from("<I4H", data, at)
            return {"file_id": fid, "wave_archives": [None if w == 0xFFFF else w for w in waves]}
        if list_name == "wave_archives":  # NNSSndArcWaveArcInfo: fileId : 24, flags : 8
            v = u32(data, at)
            return {"file_id": v & 0xFFFFFF, "single_load": bool(v >> 24 & 1),
                    **({"flags": v >> 24} if v >> 25 else {})}
        if list_name == "players":  # NNSSndArcPlayerInfo
            seq_max, pad, channels, heap = struct.unpack_from("<BBHI", data, at)
            return {"seq_max": seq_max, "channels": channel_list(channels), "heap_size": heap,
                    **reserved(bytes([pad]))}
        if list_name == "groups":  # NNSSndArcGroupInfo
            items = []
            for j in range(u32(data, at)):
                kind, load, pad, index = struct.unpack_from("<BBHI", data, at + 4 + 8 * j)
                if kind >= len(SND_TYPES) or load >> len(LOAD_FLAGS) or pad:
                    raise DataError(f"sdat: a group item {kind}/{load}/{pad} Kiloflop does not name")
                items.append({"type": SND_TYPES[kind], "load": [f for b, f in enumerate(LOAD_FLAGS) if load >> b & 1],
                              "index": index})
            return {"items": items}
        if list_name == "stream_players":  # NNSSndArcStrmPlayerInfo: numChannels, chNoList[16], 7 reserved
            n = data[at]
            ch = list(data[at + 1:at + 17])
            if any(c != 0xFF for c in ch[n:]):
                raise DataError("sdat: a stream player's unused channel is not 0xFF")
            return {"channels": ch[:n], **reserved(data[at + 17:at + 24])}
        # streams: NNSSndArcStrmInfo, 4 reserved bytes after it
        fid, volume, pprio, player, flags = struct.unpack_from("<IBBBB", data, at)
        return {"file_id": fid, "volume": volume, "player_priority": pprio, "player": player,
                "force_stereo": bool(flags & 1), **({"flags": flags} if flags >> 1 else {}),
                **reserved(data[at + 8:at + 12])}

    # --- encode ---------------------------------------------------------------------------------------------------

    def encode(self, doc, files):
        file_names = [str(n) for n in items_of(doc, "files")]
        file_id = {n: i for i, n in enumerate(file_names)}
        if len(file_id) != len(file_names):
            raise DataError("files: a name is listed twice")
        lists = {k: items_of(doc, k) for k in LISTS}
        lists = number_references(lists)
        with_symbols = bool(doc.get("symbols", True))
        if not with_symbols and any(isinstance(r, dict) and r.get("name") is not None for v in lists.values()
                                    for r in v):
            raise DataError("symbols: false, yet an entry has a name")
        # SYMB
        tables, strings = bytearray(), bytearray()
        offsets = []
        base = 0x40
        table_size = sum(4 + (8 if k == 1 else 4) * len(lists[name]) for k, name in enumerate(LISTS))
        string_at = base + table_size
        for k, name in enumerate(LISTS):
            offsets.append(base + len(tables))
            rows = lists[name]
            tables += struct.pack("<I", len(rows))
            for row in rows:
                label = row.get("name") if isinstance(row, dict) else None
                if label is None:
                    off = 0
                else:
                    off = string_at + len(strings)
                    strings += str(label).encode("latin-1") + b"\0"
                tables += struct.pack("<II", off, 0) if k == 1 else struct.pack("<I", off)
        if with_symbols and any(lists["sequence_archives"]):  # this would need name lists of their sequences
            raise DataError("sequence_archives: Kiloflop does not build an archive with symbols and sequence "
                            "archives yet")
        # The block's own size counts the zero bytes to the next 4-byte boundary; the header's does not.
        symb = struct.pack("<8I", *offsets) + bytes(24) + bytes(tables) + bytes(strings)
        symb = b"SYMB" + struct.pack("<I", align(8 + len(symb), 4)) + symb
        # INFO
        body = bytearray()
        offsets = []
        for name in LISTS:
            rows = lists[name]
            offsets.append(0x40 + len(body))
            table_at = len(body)
            body += bytes(4 + 4 * len(rows))
            struct.pack_into("<I", body, table_at, len(rows))
            for i, row in enumerate(rows):
                if row is None:
                    continue
                if not isinstance(row, dict):
                    raise DataError(f"{name}[{i}]: a mapping or null expected")
                struct.pack_into("<I", body, table_at + 4 + 4 * i, 0x40 + len(body))
                body += self.pack_entry(name, row, file_id, f"{name}[{i}]")
        info = b"INFO" + struct.pack("<I", 0x40 + len(body)) + struct.pack("<8I", *offsets) + bytes(24) + bytes(body)
        # FAT and FILE
        if not with_symbols:
            symb = b""
        symb_at = HEADER_SIZE if with_symbols else 0
        info_at = align(HEADER_SIZE + len(symb), 4)
        fat_at = align(info_at + len(info), 4)
        fat_size = 12 + 16 * len(file_names)
        file_at = align(fat_at + fat_size, 4)
        image = bytearray()
        fat = bytearray(b"FAT " + struct.pack("<II", fat_size, len(file_names)))
        at = file_at + 16
        for n in file_names:
            if n not in files:
                raise DataError(f"files: no payload file {n!r}")
            payload = files[n]
            start = align(at + len(image), 32)
            image += bytes(start - at - len(image))
            fat += struct.pack("<4I", start, len(payload), 0, 0)
            image += payload
        image += bytes(align(at + len(image), 32) - at - len(image))
        file_block = b"FILE" + struct.pack("<III", 16 + len(image), len(file_names), 0) + bytes(image)
        total = file_at + len(file_block)
        head = struct.pack("<4sHHIHH", SIGNATURE, 0xFEFF, int(doc.get("version", 0x100)), total, HEADER_SIZE,
                           4 if with_symbols else 3)
        head += struct.pack("<8I", symb_at, len(symb), info_at, len(info), fat_at, fat_size, file_at, len(file_block))
        out = bytearray(head + bytes(16))
        for at, block in ((symb_at, symb), (info_at, info), (fat_at, bytes(fat)), (file_at, file_block)):
            if not block:
                continue
            out += bytes(at - len(out))
            out += block
        return bytes(out)

    def pack_entry(self, list_name: str, row: dict, file_id: dict, where: str) -> bytes:
        def fid() -> int:
            n = row.get("file")
            if n not in file_id:
                raise DataError(f"{where}.file: {n!r} is not in `files:`")
            return file_id[n]

        def num(key: str, bits: int = 8) -> int:
            v = row.get(key)
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v < 1 << bits:
                raise DataError(f"{where}.{key}: a number from 0 to {(1 << bits) - 1} expected, not {v!r}")
            return v

        def res(size: int) -> bytes:
            raw = bytes.fromhex(str(row.get("reserved", "")))
            if len(raw) > size:
                raise DataError(f"{where}.reserved: at most {size} bytes")
            return raw.ljust(size, b"\0")

        if list_name == "sequences":
            return struct.pack("<IHBBBB", fid(), num("bank", 16), num("volume"), num("channel_priority"),
                               num("player_priority"), num("player")) + res(2)
        if list_name == "sequence_archives":
            return struct.pack("<I", fid())
        if list_name == "banks":
            waves = row.get("wave_archives")
            if not isinstance(waves, list) or len(waves) != 4:
                raise DataError(f"{where}.wave_archives: four (number or null) expected")
            return struct.pack("<I4H", fid(), *[0xFFFF if w is None else w for w in waves])
        if list_name == "wave_archives":
            flags = row.get("flags", int(bool(row.get("single_load"))))
            return struct.pack("<I", fid() | flags << 24)
        if list_name == "players":
            return struct.pack("<BBHI", num("seq_max"), res(1)[0], channel_mask(row.get("channels"), where),
                               num("heap_size", 32))
        if list_name == "groups":
            items = row.get("items")
            if not isinstance(items, list):
                raise DataError(f"{where}.items: a list expected")
            out = bytearray(struct.pack("<I", len(items)))
            for j, it in enumerate(items):
                if not isinstance(it, dict) or it.get("type") not in SND_TYPES:
                    raise DataError(f"{where}.items[{j}].type: one of {', '.join(SND_TYPES)}")
                load = 0
                for f in it.get("load") or []:
                    if f not in LOAD_FLAGS:
                        raise DataError(f"{where}.items[{j}].load: {f!r} is not one of {', '.join(LOAD_FLAGS)}")
                    load |= 1 << LOAD_FLAGS.index(f)
                out += struct.pack("<BBHI", SND_TYPES.index(it["type"]), load, 0, it.get("index", 0))
            return bytes(out)
        if list_name == "stream_players":
            ch = row.get("channels")
            if not isinstance(ch, list) or len(ch) > 16:
                raise DataError(f"{where}.channels: at most 16 channel numbers")
            return bytes([len(ch), *ch]) + b"\xff" * (16 - len(ch)) + res(7)
        flags = row.get("flags", int(bool(row.get("force_stereo"))))
        return struct.pack("<IBBBB", fid(), num("volume"), num("player_priority"), num("player"), flags) + res(4)


def channel_list(mask: int) -> list[int]:
    return [c for c in range(16) if mask >> c & 1]


def channel_mask(channels, where: str) -> int:
    if not isinstance(channels, list) or not all(isinstance(c, int) and 0 <= c < 16 for c in channels):
        raise DataError(f"{where}.channels: a list of channel numbers 0..15 expected")
    mask = 0
    for c in channels:
        mask |= 1 << c
    return mask


# --- references by label: a sequence's bank and player, a bank's wave archives, a group item, a stream's player ---

REFERENCES = {  # list -> {field: the list its number indexes}
    "sequences": {"bank": "banks", "player": "players"},
    "banks": {"wave_archives": "wave_archives"},
    "streams": {"player": "stream_players"},
}
GROUP_ITEM_LISTS = {"sequence": "sequences", "bank": "banks", "wave_archive": "wave_archives",
                    "sequence_archive": "sequence_archives"}


def labels(rows: list) -> dict[int, str]:
    """index -> label, for the entries whose label names only them."""
    names = [r.get("name") if isinstance(r, dict) else None for r in rows]
    return {i: n for i, n in enumerate(names) if n is not None and names.count(n) == 1}


def name_references(entries: dict[str, list]) -> None:
    """The numbers that index another list, as that entry's label (a number with no label stays a number)."""
    named = {k: labels(v) for k, v in entries.items()}

    def show(target: str, v):
        return named[target].get(v, v) if isinstance(v, int) else v

    for list_name, fields in REFERENCES.items():
        for row in entries[list_name]:
            if row is None:
                continue
            for f, target in fields.items():
                v = row[f]
                row[f] = [show(target, x) for x in v] if isinstance(v, list) else show(target, v)
    for row in entries["groups"]:
        if row is not None:
            for it in row["items"]:
                it["index"] = show(GROUP_ITEM_LISTS[it["type"]], it["index"])


def number_references(lists: dict[str, list]) -> dict[str, list]:
    """The labels name_references wrote, back as numbers (a copy; a number stays as it is)."""
    index = {k: {n: i for i, n in labels(v).items()} for k, v in lists.items()}

    def num(target: str, v, where: str):
        if v is None or isinstance(v, int) and not isinstance(v, bool):
            return v
        if v not in index[target]:
            raise DataError(f"{where}: no {target} entry labelled {v!r}")
        return index[target][v]

    out = {k: [dict(r) if isinstance(r, dict) else r for r in v] for k, v in lists.items()}
    for list_name, fields in REFERENCES.items():
        for i, row in enumerate(out[list_name]):
            if not isinstance(row, dict):
                continue
            for f, target in fields.items():
                v = row.get(f)
                w = f"{list_name}[{i}].{f}"
                row[f] = [num(target, x, w) for x in v] if isinstance(v, list) else num(target, v, w)
    for i, row in enumerate(out["groups"]):
        if isinstance(row, dict) and isinstance(row.get("items"), list):
            items = []
            for j, it in enumerate(row["items"]):
                if isinstance(it, dict) and it.get("type") in GROUP_ITEM_LISTS:
                    it = {**it, "index": num(GROUP_ITEM_LISTS[it["type"]], it.get("index"),
                                             f"groups[{i}].items[{j}].index")}
                items.append(it)
            row["items"] = items
    return out
