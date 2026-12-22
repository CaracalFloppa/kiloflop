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

import re
import struct

from . import wav
from .base import Codec, DataError, items_of
from .yamlout import Note

SIGNATURE = b"SDAT"
HEADER_SIZE = 0x40
LISTS = ("sequences", "sequence_archives", "banks", "wave_archives", "players", "groups", "stream_players",
         "streams")
EXTENSIONS = {"sequences": "sseq", "sequence_archives": "ssar", "banks": "sbnk", "wave_archives": "swar",
              "streams": "strm"}
SND_TYPES = ["sequence", "bank", "wave_archive", "sequence_archive"]  # NNSSndArcSndType, a group item's type
LOAD_FLAGS = ["sequence", "bank", "wave", "sequence_archive"]  # NNS_SND_ARC_LOAD_*: a group item's loadFlag bits
SAFE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*")


def u32(data: bytes, at: int) -> int:
    if at + 4 > len(data):
        raise DataError(f"sdat: reading 0x{at:x} runs past the end")
    return struct.unpack_from("<I", data, at)[0]


def cstring(data: bytes, at: int) -> str:
    end = data.index(b"\0", at)
    return data[at:end].decode("latin-1")


def align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def reserved(raw: bytes) -> dict:
    """Bytes the format reserves, kept only when not zero."""
    return {"reserved": raw.hex()} if raw.strip(b"\0") else {}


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
                    label = row["name"] if row["name"] and SAFE.fullmatch(row["name"]) else f"{list_name}_{i}"
                    file_names[fid] = f"{label}.{EXTENSIONS[list_name]}"
                row["file"] = file_names[fid]
                # The file id goes where the entry had it: after the name.
                rows_order = {"name": row.pop("name"), "file": row.pop("file")}
                entries[list_name][i] = {**rows_order, **row}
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
        seqarc_sub = bytearray()  # the lists of the sequences in sequence archives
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
        symb = struct.pack("<8I", *offsets) + bytes(24) + bytes(tables) + bytes(seqarc_sub) + bytes(strings)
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
            payload = files[n] if n in files else None
            if payload is None:
                raise DataError(f"files: no payload file {n!r}")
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


# --- the files in the archive ---------------------------------------------------------------------------------------
# Each is an SNDBinaryFileHeader (signature, 0xFEFF, version, file size, header size 0x10, block count) and blocks.

WAVE_FORMATS = ["pcm8", "pcm16", "adpcm"]  # SNDWaveParam.format (SND_WAVE_FORMAT_PCM8, _PCM16, _ADPCM)


def file_header(sig: bytes, version: int, size: int, blocks: int) -> bytes:
    return struct.pack("<4sHHIHH", sig, 0xFEFF, version, size, 0x10, blocks)


def read_header(data: bytes, sig: bytes, blocks: int, where: str) -> int:
    """The file's version, after checking its header."""
    if len(data) < 0x10:
        raise DataError(f"{where}: too short")
    s, bom, version, size, hsize, n = struct.unpack_from("<4sHHIHH", data, 0)
    if s != sig or bom != 0xFEFF or size != len(data) or hsize != 0x10 or n != blocks:
        raise DataError(f"{where}: not a {sig.decode()} file that Kiloflop lays out")
    return version


# The DS's IMA ADPCM (GBATEK "DS Sound"): the step table, the index change of a code's low 3 bits.
ADPCM_STEPS = [7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80,
               88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544,
               598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749,
               3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635,
               13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767]
ADPCM_INDEX = [-1, -1, -1, -1, 2, 4, 6, 8]


def adpcm_step(p: int, index: int, code: int) -> tuple[int, int]:
    """The next sample and step index after `code`, as the DS's mixer decodes (clamped to -0x7FFF..0x7FFF)."""
    s = ADPCM_STEPS[index]
    d = s >> 3
    if code & 1:
        d += s >> 2
    if code & 2:
        d += s >> 1
    if code & 4:
        d += s
    p = max(p - d, -0x7FFF) if code & 8 else min(p + d, 0x7FFF)
    return p, min(max(index + ADPCM_INDEX[code & 7], 0), 88)


def adpcm_decode(data: bytes) -> list[int]:
    """The 16-bit samples of a DS ADPCM wave (its 4-byte header's sample first)."""
    p, index = struct.unpack_from("<hB", data, 0)
    out = [p]
    for b in data[4:]:
        for code in (b & 0xF, b >> 4):
            p, index = adpcm_step(p, index, code)
            out.append(p)
    return out


def adpcm_encode(samples: list[int], index: int) -> bytes:
    """`samples` as DS ADPCM, from the step index `index`: the usual IMA encoder (each code the difference to the
    decoder's prediction, quantized down). Decoding one of the original's waves and
    encoding it gives most of them back; WaveArchive checks."""
    if not samples:
        raise DataError("adpcm: no samples")
    p = max(min(samples[0], 0x7FFF), -0x7FFF)
    out = bytearray(struct.pack("<hBB", p, index, 0))
    codes = []
    for x in samples[1:]:
        s = ADPCM_STEPS[index]
        diff = x - p
        code = 8 if diff < 0 else 0
        diff = abs(diff)
        if diff >= s:
            code |= 4
            diff -= s
        if diff >= s >> 1:
            code |= 2
            diff -= s >> 1
        if diff >= s >> 2:
            code |= 1
        p, index = adpcm_step(p, index, code)
        codes.append(code)
    codes.append(0)
    out += bytes(codes[i] | codes[i + 1] << 4 for i in range(0, len(codes) - 1, 2))
    return bytes(out)


def wave_to_wav(fmt: int, rate: int, samples: bytes, where: str) -> bytes:
    if fmt == 0:
        return wav.write(rate, 8, bytes(b ^ 0x80 for b in samples))  # signed on the DS, unsigned in WAV
    if fmt == 1:
        return wav.write(rate, 16, samples)
    if fmt == 2:
        return wav.write(rate, 4, samples, adpcm=True)
    raise DataError(f"{where}: wave format {fmt}")


def wav_to_wave(data: bytes, where: str, adpcm_index: int | None = None) -> tuple[int, int, bytes]:
    """(SNDWaveParam.format, rate, the DS's sample bytes) of a WAV file; a 16-bit one is encoded as ADPCM when
    `adpcm_index` (the first step index) is given."""
    kind, rate, samples = wav.read(data, where)
    if rate > 0xFFFF:
        raise DataError(f"{where}: {rate} Hz; at most 65535")
    if kind == "pcm8":
        return 0, rate, bytes(b ^ 0x80 for b in samples)
    if kind == "pcm16" and adpcm_index is not None:
        if not 0 <= adpcm_index <= 88:
            raise DataError(f"{where}: adpcm_index is 0..88")
        values = list(struct.unpack(f"<{len(samples) // 2}h", samples[:len(samples) // 2 * 2]))
        if len(values) % 2 == 0:
            raise DataError(f"{where}: an ADPCM wave has an odd number of samples (the header's and two a byte)")
        return 2, rate, adpcm_encode(values, adpcm_index)
    return WAVE_FORMATS.index(kind), rate, samples


class WaveArchive(Codec):
    """A wave archive (.swar, SNDWaveArc): the DATA block's 32 bytes the loader fills (zero in the file), the
    wave count, each wave's offset, then the waves back to back, each an SNDWaveParam (format, loop flag, rate,
    timer, loop start and loop length in words) and its samples. The waves decode to WAV files (wave_000.wav ...;
    the format, the rate and the samples are the WAV's own: an ADPCM wave is one IMA ADPCM block, the DS's bytes
    as they are), the rest of each SNDWaveParam to YAML. An ADPCM wave too long for one block (more than 65,535
    samples) is a 16-bit WAV with `adpcm_index`, the first step index, which the build encodes again (the usual
    IMA encoder, which gives the original's wave back), or where it would not, its bytes as they are
    (`wave_NNN.adpcm.raw`, with `rate`). A 16-bit WAV with `adpcm_index` is how to put an edited sound back as
    ADPCM. The loop start counts 4-byte words from the first sample byte (with an ADPCM wave's 4-byte header),
    the loop length words after it; edit them with the samples."""

    name = "swar"
    page = "sound_files"
    media = True
    title = "Wave archive: the waves as WAV files"

    def decode(self, data):
        version = read_header(data, b"SWAR", 1, self.name)
        sig, size = struct.unpack_from("<4sI", data, 0x10)
        if sig != b"DATA" or 0x10 + size != len(data) or data[0x18:0x38].strip(b"\0"):
            raise DataError(f"{self.name}: a DATA block Kiloflop does not lay out")
        count = u32(data, 0x38)
        offs = list(struct.unpack_from(f"<{count}I", data, 0x3C)) + [len(data)]
        if offs[0] != 0x3C + 4 * count or offs != sorted(offs):
            raise DataError(f"{self.name}: the waves are not back to back")
        waves, files = [], {}
        for i in range(count):
            fmt, loop, rate, timer, loop_start, loop_len = struct.unpack_from("<BBHHHI", data, offs[i])
            if loop > 1:
                raise DataError(f"{self.name}: wave {i}'s loop flag is {loop}")
            name = f"wave_{i:03d}.wav"
            samples = data[offs[i] + 12:offs[i + 1]]
            row = {"file": name}
            if fmt == 2 and not wav.fits_one_block(len(samples)):
                # Too long for one IMA ADPCM block: 16-bit samples, encoded again by the build, where that
                # gives the wave back; else the ADPCM bytes as they are.
                if len(samples) >= 4 and samples[3] == 0 and \
                        adpcm_encode(adpcm_decode(samples), samples[2]) == samples:
                    values = adpcm_decode(samples)
                    files[name] = wav.write(rate, 16, struct.pack(f"<{len(values)}h", *values))
                    row["adpcm_index"] = samples[2]
                else:
                    name = row["file"] = f"wave_{i:03d}.adpcm.raw"
                    files[name] = samples
                    row["rate"] = rate
            else:
                files[name] = wave_to_wav(fmt, rate, samples, f"{self.name}: wave {i}")
            waves.append({**row, "loop": bool(loop), "timer": timer, "loop_start": loop_start,
                          "loop_length": loop_len})
        return {"format": self.name, "version": version, "waves": waves}, files

    def encode(self, doc, files):
        waves = items_of(doc, "waves")
        body = bytearray()
        offs = []
        at = 0x3C + 4 * len(waves)
        for i, w in enumerate(waves):
            if not isinstance(w, dict) or w.get("file") not in files:
                raise DataError(f"waves[{i}]: {{file: <a WAV file>, ...}} expected")
            if str(w["file"]).endswith(".raw"):  # ADPCM bytes kept as they are
                fmt, rate, samples = 2, int(w.get("rate", 0)), files[w["file"]]
            else:
                fmt, rate, samples = wav_to_wave(files[w["file"]], w["file"], w.get("adpcm_index"))
            offs.append(at + len(body))
            body += struct.pack("<BBHHHI", fmt, bool(w.get("loop")), rate, int(w.get("timer", 0)),
                                int(w.get("loop_start", 0)), int(w.get("loop_length", 0))) + samples
        block = b"DATA" + struct.pack("<I", 0x2C + 4 * len(waves) + len(body)) + bytes(32) + \
            struct.pack(f"<I{len(waves)}I", len(waves), *offs) + bytes(body)
        return file_header(b"SWAR", int(doc.get("version", 0x100)), 0x10 + len(block), 1) + block


class Stream(Codec):
    """A stream (.strm, the SDK's STRM: a HEAD block, then a DATA block of sample blocks). The streams are
    mono 8-bit PCM: the samples decode to a WAV file, HEAD's other fields to YAML. The build lays out the blocks
    again (`block_samples` a block, the last one shorter) and pads DATA with zeros to a 4-byte boundary."""

    name = "strm"
    page = "sound_files"
    media = True
    title = "Stream: the samples as a WAV file"

    def decode(self, data):
        version = read_header(data, b"STRM", 2, self.name)
        sig, size = struct.unpack_from("<4sI", data, 0x10)
        if sig != b"HEAD" or size != 0x50:
            raise DataError(f"{self.name}: a HEAD block Kiloflop does not read")
        (fmt, loop, channels, unk, rate, timer, loop_offset, samples, data_offset, blocks, block_len, block_samples,
         last_len, last_samples) = struct.unpack_from("<BBBBHHIIIIIIII", data, 0x18)
        if fmt != 0 or channels != 1 or data_offset != 0x68 or data[0x40:0x60].strip(b"\0") or \
                block_len != block_samples or last_len != last_samples:
            raise DataError(f"{self.name}: only mono 8-bit PCM streams are decoded")
        dsig, dsize = struct.unpack_from("<4sI", data, 0x60)
        pcm = data[0x68:0x68 + samples]
        if dsig != b"DATA" or 0x60 + dsize != len(data) or data[0x68 + samples:].strip(b"\0") or \
                blocks != max(1, -(-samples // block_samples)) or \
                last_samples != samples - (blocks - 1) * block_samples:
            raise DataError(f"{self.name}: a DATA block Kiloflop does not lay out")
        doc = {"format": self.name, "version": version, "file": "stream.wav", "loop": bool(loop),
               "loop_offset": loop_offset, "timer": timer, "block_samples": block_samples, **reserved(bytes([unk]))}
        return doc, {"stream.wav": wave_to_wav(0, rate, pcm, self.name)}

    def encode(self, doc, files):
        name = doc.get("file")
        if name not in files:
            raise DataError(f"file: no WAV file {name!r}")
        fmt, rate, pcm = wav_to_wave(files[name], name)
        if fmt != 0:
            raise DataError(f"{name}: a stream is 8-bit PCM here")
        per = doc.get("block_samples")
        if not isinstance(per, int) or per <= 0:
            raise DataError("block_samples: a positive number")
        n = len(pcm)
        blocks = max(1, -(-n // per))
        last = n - (blocks - 1) * per
        unk = bytes.fromhex(str(doc.get("reserved", "00")))[0]
        head = b"HEAD" + struct.pack("<I", 0x50) + struct.pack(
            "<BBBBHHIIIIIIII", 0, bool(doc.get("loop")), 1, unk, rate, int(doc.get("timer", 0)),
            int(doc.get("loop_offset", 0)), n, 0x68, blocks, per, per, last, last) + bytes(0x20)
        body = pcm + bytes(-n % 4)
        block = b"DATA" + struct.pack("<I", 8 + len(body)) + body
        return file_header(b"STRM", int(doc.get("version", 0x100)), 0x10 + len(head) + len(block), 2) + head + block


INST_TYPES = {0: None, 1: "pcm", 2: "psg", 3: "noise", 4: "direct_pcm", 5: "null", 16: "drum_set",
              17: "key_split"}  # SND_INST_*
INST_TYPE_IDS = {v: k for k, v in INST_TYPES.items() if v}
PARAM_FIELDS = ("wave", "wave_archive", "key", "attack", "decay", "sustain", "release", "pan")  # SNDInstParam


def param_decode(data: bytes, at: int) -> dict:
    return dict(zip(PARAM_FIELDS, struct.unpack_from("<HHBBBBBB", data, at), strict=True))


def param_encode(row: dict, where: str) -> bytes:
    try:
        return struct.pack("<HHBBBBBB", *(int(row[f]) for f in PARAM_FIELDS))
    except (KeyError, TypeError, ValueError, struct.error) as e:
        raise DataError(f"{where}: {', '.join(PARAM_FIELDS)} (numbers) expected ({e})") from e


class InstrumentBank(Codec):
    """An instrument bank (.sbnk, SNDBankData): the DATA block's 32 bytes the loader fills (zero in the file),
    the instrument count, an SNDInstOffset each (type, u16 offset), then the instruments' data in instrument order:
    an SNDInstParam (wave, wave archive, original key, attack, decay, sustain, release, pan) for a single one, for
    a drum set its lowest and highest key and an {u8 type, pad, SNDInstParam} a key, for a key split its 8 upper
    keys and one such entry a region. The instruments decode to YAML, each on its line; `data_order` keeps the
order the bank tool wrote their data in, where it is not the instruments' own (with any bytes between them no
instrument uses, `{unused: <hex>}`), and an instrument whose data are another's is `{same_as: <its number>}`."""

    name = "sbnk"
    page = "sound_files"
    title = "Instrument bank: the instruments"

    def decode(self, data):
        version = read_header(data, b"SBNK", 1, self.name)
        sig, size = struct.unpack_from("<4sI", data, 0x10)
        if sig != b"DATA" or 0x10 + size != len(data) or data[0x18:0x38].strip(b"\0"):
            raise DataError(f"{self.name}: a DATA block Kiloflop does not lay out")
        count = u32(data, 0x38)
        insts = []
        words = struct.unpack_from(f"<{count}I", data, 0x3C)
        # The order the instruments' data come in (the bank tool's, not the instruments'), for the build.
        first: dict[int, int] = {}  # an instrument whose data another's are: {same_as: <that one>}
        for i, w in enumerate(words):
            if w & 0xFF:
                first.setdefault(w, i)
        order = sorted((w >> 8 & 0xFFFF, i) for w, i in first.items())
        for i in range(count):
            word = words[i]
            if word & 0xFF and first[word] != i:
                insts.append(Note({"same_as": first[word]}, str(i)))
                continue
            kind, at, top = word & 0xFF, word >> 8 & 0xFFFF, word >> 24
            if kind not in INST_TYPES or top or (kind == 0) != (at == 0):
                raise DataError(f"{self.name}: instrument {i} has the offset word {word:#x}")
            name = INST_TYPES[kind]
            if name is None:
                insts.append(Note(None, str(i)))
            elif kind < 16:
                insts.append(Note({"type": name, **param_decode(data, at)}, str(i)))
            elif name == "drum_set":
                lo, hi = data[at], data[at + 1]
                insts.append(Note({"type": name, "min": lo, "max": hi,
                                   "keys": [self.entry(data, at + 2 + 12 * k) for k in range(hi - lo + 1)]},
                                  str(i)))
            else:
                keys = list(data[at:at + 8])
                regions = sum(1 for k in keys if k)
                insts.append(Note({"type": name, "keys": keys,
                                   "regions": [self.entry(data, at + 8 + 12 * k) for k in range(regions)]}, str(i)))
        doc = {"format": self.name, "version": version, "instruments": insts}
        # Bytes between two instruments' data that no instrument uses (two banks hold a key split's copy whose
        # instrument points at an equal one) stay in their place, as {unused: <hex>}.
        layout, at = [], 0x3C + 4 * count
        for start, i in order:
            if start > at:
                layout.append({"unused": data[at:start].hex()})
            layout.append(i)
            at = start + self.data_size(data, words[i])
        if layout != sorted(i for _at, i in order):
            doc["data_order"] = layout
        return doc, {}

    @staticmethod
    def data_size(data: bytes, word: int) -> int:
        kind, at = word & 0xFF, word >> 8 & 0xFFFF
        if kind < 16:
            return 10
        if kind == 16:
            return 2 + 12 * (data[at + 1] - data[at] + 1)
        return 8 + 12 * sum(1 for k in data[at:at + 8] if k)

    def entry(self, data: bytes, at: int) -> dict:
        kind, pad = data[at], data[at + 1]
        if kind not in INST_TYPES or kind >= 16 or pad:
            raise DataError(f"{self.name}: an entry of type {kind} (pad {pad})")
        return {"type": INST_TYPES[kind], **param_decode(data, at + 2)}

    def encode(self, doc, files):
        insts = items_of(doc, "instruments")
        base = 0x3C + 4 * len(insts)
        words, body = [0] * len(insts), bytearray()
        order = doc.get("data_order") or []
        if not isinstance(order, list) or not all(isinstance(i, int) and 0 <= i < len(insts) or
                                                  isinstance(i, dict) and set(i) == {"unused"} for i in order):
            raise DataError("data_order: instrument numbers and {unused: <hex>}")
        order = order + [i for i in range(len(insts)) if i not in order]
        for i in order:
            if isinstance(i, dict):
                body += bytes.fromhex(str(i["unused"]))
                continue
            inst = insts[i]
            where = f"instruments[{i}]"
            if inst is None or isinstance(inst, dict) and "same_as" in inst:
                continue
            kind = INST_TYPE_IDS.get(inst.get("type")) if isinstance(inst, dict) else None
            if kind is None:
                raise DataError(f"{where}.type: one of {', '.join(INST_TYPE_IDS)}")
            words[i] = kind | (base + len(body)) << 8
            if kind < 16:
                body += param_encode(inst, where)
            elif kind == 16:
                keys = inst.get("keys") or []
                lo, hi = int(inst.get("min", 0)), int(inst.get("max", 0))
                if len(keys) != hi - lo + 1:
                    raise DataError(f"{where}.keys: {hi - lo + 1} entries for keys {lo}..{hi}")
                body += bytes([lo, hi]) + b"".join(self.pack_entry(k, f"{where}.keys[{j}]")
                                                   for j, k in enumerate(keys))
            else:
                keys, regions = inst.get("keys") or [], inst.get("regions") or []
                if len(keys) != 8 or len(regions) != sum(1 for k in keys if k):
                    raise DataError(f"{where}: 8 keys, and a region for each that is not 0")
                body += bytes(keys) + b"".join(self.pack_entry(r, f"{where}.regions[{j}]")
                                               for j, r in enumerate(regions))
        for i, inst in enumerate(insts):
            if isinstance(inst, dict) and "same_as" in inst:
                j = inst["same_as"]
                if not isinstance(j, int) or not 0 <= j < len(insts) or not words[j]:
                    raise DataError(f"instruments[{i}].same_as: the number of an instrument with data")
                words[i] = words[j]
        body += bytes(-len(body) % 4)
        block = b"DATA" + struct.pack("<I", 0x2C + 4 * len(insts) + len(body)) + bytes(32) + \
            struct.pack(f"<I{len(insts)}I", len(insts), *words) + bytes(body)
        return file_header(b"SBNK", int(doc.get("version", 0x100)), 0x10 + len(block), 1) + block

    @staticmethod
    def pack_entry(row, where: str) -> bytes:
        kind = INST_TYPE_IDS.get(row.get("type")) if isinstance(row, dict) else None
        if kind is None or kind >= 16:
            raise DataError(f"{where}.type: pcm, psg, noise, direct_pcm or null")
        return bytes([kind, 0]) + param_encode(row, where)


# --- Sequences (SSEQ): the sequence commands as text ---------------------------------------------------------

# The sequence commands (NitroSDK nitro/snd/common/mml.h), by their byte; the player reads them (the ARM7's
# sequencer): `arg` is the argument the prefixes `random` / `var` replace, `before` the arguments before it.
SEQ_NAMES = {
    0x80: "wait", 0x81: "prg", 0x93: "open_track", 0x94: "jump", 0x95: "call", 0xB0: "setvar", 0xB1: "addvar",
    0xB2: "subvar", 0xB3: "mulvar", 0xB4: "divvar", 0xB5: "shiftvar", 0xB6: "randvar", 0xB8: "cmp_eq",
    0xB9: "cmp_ge", 0xBA: "cmp_gt", 0xBB: "cmp_le", 0xBC: "cmp_lt", 0xBD: "cmp_ne", 0xC0: "pan", 0xC1: "volume",
    0xC2: "main_volume", 0xC3: "transpose", 0xC4: "pitch_bend", 0xC5: "bend_range", 0xC6: "prio",
    0xC7: "note_wait", 0xC8: "tie", 0xC9: "porta", 0xCA: "mod_depth", 0xCB: "mod_speed", 0xCC: "mod_type",
    0xCD: "mod_range", 0xCE: "porta_sw", 0xCF: "porta_time", 0xD0: "attack", 0xD1: "decay", 0xD2: "sustain",
    0xD3: "release", 0xD4: "loop_start", 0xD5: "volume2", 0xD6: "printvar", 0xD7: "mute", 0xE0: "mod_delay",
    0xE1: "tempo", 0xE3: "sweep_pitch", 0xFC: "loop_end", 0xFD: "ret", 0xFE: "alloc_track", 0xFF: "fin",
}
SEQ_IDS = {v: k for k, v in SEQ_NAMES.items()}
PREFIX_IF, PREFIX_RANDOM, PREFIX_VAR = 0xA2, 0xA0, 0xA1


def seq_args(cmd: int) -> tuple[list[str], str | None]:
    """(the arguments before the one a prefix may replace, that one's type or None) of command `cmd`: u8, s16,
    var (a MIDI variable-length number), u24 (an offset into the data: a label), u16."""
    if cmd < 0x80:
        return ["u8"], "var"  # the key is the command; the velocity, the length
    group = cmd & 0xF0
    if group == 0x80:
        return [], "var"
    if cmd == 0x93:
        return ["u8", "u24"], None
    if cmd in (0x94, 0x95):
        return ["u24"], None
    if group == 0xB0:
        return ["u8"], "s16"
    if group in (0xC0, 0xD0):
        return [], "u8"
    if group == 0xE0:
        return [], "s16"
    if cmd == 0xFE:
        return ["u16"], None
    return [], None


def read_var(data: bytes, at: int) -> tuple[int, int]:
    value = 0
    for n in range(4):
        if at + n >= len(data):
            raise DataError("sseq: a number runs past the end")
        b = data[at + n]
        value = value << 7 | b & 0x7F
        if not b & 0x80:
            return value, at + n + 1
    raise DataError("sseq: a number longer than 4 bytes")


def var_bytes(value: int) -> bytes:
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    return bytes(reversed(out))


def read_typed(data: bytes, at: int, kind: str) -> tuple[int, int]:
    size = {"u8": 1, "u16": 2, "s16": 2, "u24": 3}.get(kind)
    if kind == "var":
        return read_var(data, at)
    if at + size > len(data):
        raise DataError("sseq: a command runs past the end")
    if kind == "s16":
        return struct.unpack_from("<h", data, at)[0], at + 2
    return int.from_bytes(data[at:at + size], "little"), at + size


def typed_bytes(value: int, kind: str) -> bytes:
    if kind == "var":
        if not 0 <= value < 1 << 28:
            raise DataError(f"sseq: {value} is not a length 0..2^28")
        return var_bytes(value)
    if kind == "s16":
        return struct.pack("<h", value)
    size = {"u8": 1, "u16": 2, "u24": 3}[kind]
    return value.to_bytes(size, "little")


def seq_disassemble(data: bytes) -> list[tuple[int, list]]:
    """(offset, [prefixes..., the command byte, its argument values]) a command, from the data's start."""
    out, at = [], 0
    while at < len(data):
        start, prefixes = at, []
        cmd = data[at]
        at += 1
        if cmd == PREFIX_IF:
            prefixes.append("if")
            cmd, at = data[at] if at < len(data) else -1, at + 1
        if cmd in (PREFIX_RANDOM, PREFIX_VAR):
            prefixes.append("random" if cmd == PREFIX_RANDOM else "var")
            cmd, at = data[at] if at < len(data) else -1, at + 1
        if cmd < 0:
            raise DataError("sseq: a prefix at the end")
        before, last = seq_args(cmd)
        if ("random" in prefixes or "var" in prefixes) and last is None:
            raise DataError(f"sseq: a prefix before {cmd:#x}, which takes no argument it replaces")
        values = []
        for kind in before:
            v, at = read_typed(data, at, kind)
            values.append(v)
        if "random" in prefixes:
            lo, at = read_typed(data, at, "s16")
            hi, at = read_typed(data, at, "s16")
            values.append(("random", lo, hi))
        elif "var" in prefixes:
            v, at = read_typed(data, at, "u8")
            values.append(("var", v))
        elif last is not None:
            v, at = read_typed(data, at, last)
            if last == "var" and var_bytes(v) != data[at - len(var_bytes(v)):at]:
                raise DataError("sseq: a number not in its shortest form")
            values.append(v)
        out.append((start, [*prefixes, cmd, *values]))
    return out


class Sequence(Codec):
    """A sequence (SSEQ: SNDBinaryFileHeader, a DATA block {u32 the commands' offset (0x1C)} and the commands).
    Each command is a line of text (`sequence.txt`): `<name> <arguments>`, a note `note <key> <velocity>
    <length>`, a jump's, call's or open_track's offset a label (`L_<offset>:` on the command there), the
    prefixes `if` before the name and `random(<min>,<max>)` / `var(<variable>)` in place of the last argument."""

    name = "sseq"
    page = "sound_files"
    media = True
    title = "Sequence: the commands as text"

    def decode(self, data):
        version = read_header(data, b"SSEQ", 1, self.name)
        size, offset = struct.unpack_from("<II", data, 0x14)
        if data[0x10:0x14] != b"DATA" or offset != 0x1C or size != len(data) - 0x10:
            raise DataError(f"{self.name}: not a sequence that Kiloflop lays out")
        body = data[0x1C:]
        for pad in range(min(3, len(body)), -1, -1):  # zeros after the last command, to a 4-byte boundary
            if body[len(body) - pad:].strip(b"\0") or (0x1C + len(body) - pad + 3) // 4 * 4 != len(data):
                continue
            try:
                commands = seq_disassemble(body[:len(body) - pad])
            except DataError:
                continue
            break
        else:
            raise DataError(f"{self.name}: commands Kiloflop does not read")
        starts = {at for at, _c in commands}
        targets = set()
        for _at, c in commands:
            cmd = next(v for v in c if isinstance(v, int))
            if cmd in (0x93, 0x94, 0x95):
                targets.add(c[-1])
        if not targets <= starts:
            raise DataError(f"{self.name}: a jump into a command")
        lines = []
        for at, c in commands:
            if at in targets:
                lines.append(f"L_{at:04X}:")
            lines.append("    " + seq_text(c))
        text = "\n".join(lines) + "\n"
        return {"format": self.name, "version": version, "file": "sequence.txt"}, {"sequence.txt": text.encode()}

    def encode(self, doc, files):
        name = doc.get("file")
        if name not in files:
            raise DataError(f"file: no sequence text {name!r}")
        try:
            text = files[name].decode("utf-8")
        except UnicodeDecodeError as e:
            raise DataError(f"{name}: not UTF-8 text") from e
        rows, labels, at = [], {}, 0
        for n, line in enumerate(text.splitlines(), 1):
            line = line.split(";", 1)[0].strip()
            if not line:
                continue
            if line.endswith(":"):
                labels[line[:-1]] = at
                continue
            parsed = seq_parse(line, f"{name}:{n}")
            rows.append((n, parsed))
            at += len(seq_bytes(parsed, {}, f"{name}:{n}", sizing=True))
        body = b"".join(seq_bytes(p, labels, f"{name}:{n}") for n, p in rows)
        body += bytes(-(0x1C + len(body)) % 4)
        return file_header(b"SSEQ", int(doc.get("version", 0x100)), 0x1C + len(body), 1) + b"DATA" + \
            struct.pack("<II", 0xC + len(body), 0x1C) + body


class SequenceArchive(Codec):
    """A sequence archive (SSAR: SNDBinaryFileHeader, a DATA block {u32 the commands' offset, u32 count, a record
    a sequence {u32 its first command's offset from the commands' start, NNSSndSeqParam: u16 bank, u8 volume, u8
    channel priority, u8 player priority, u8 player, 2 zero bytes}}, then the commands all the sequences share,
    zeros to a 4-byte boundary). The records are YAML rows, each naming its first command by its label; the
    commands are text (`sequence.txt`) as a sequence's are, labelled where a record or a jump points."""

    name = "ssar"
    page = "sound_files"
    media = True
    title = "Sequence archive: the sequences' records, the commands as text"
    RECORD = 12

    def decode(self, data):
        version = read_header(data, b"SSAR", 1, self.name)
        size, offset, count = struct.unpack_from("<III", data, 0x14)
        if data[0x10:0x14] != b"DATA" or size != len(data) - 0x10 or offset != 0x20 + self.RECORD * count:
            raise DataError(f"{self.name}: not a sequence archive that Kiloflop lays out")
        records = [struct.unpack_from("<IHBBBBH", data, 0x20 + self.RECORD * i) for i in range(count)]
        body = data[offset:]
        for pad in range(min(3, len(body)), -1, -1):
            if body[len(body) - pad:].strip(b"\0") or (offset + len(body) - pad + 3) // 4 * 4 != len(data):
                continue
            try:
                commands = seq_disassemble(body[:len(body) - pad])
            except DataError:
                continue
            break
        else:
            raise DataError(f"{self.name}: commands Kiloflop does not read")
        starts = {at for at, _c in commands}
        targets = {r[0] for r in records}
        for _at, c in commands:
            cmd = next(v for v in c if isinstance(v, int))
            if cmd in (0x93, 0x94, 0x95):
                targets.add(c[-1])
        if not targets <= starts or any(r[6] for r in records):
            raise DataError(f"{self.name}: a record or jump into a command, or a reserved field set")
        lines = []
        for at, c in commands:
            if at in targets:
                lines.append(f"L_{at:04X}:")
            lines.append("    " + seq_text(c))
        rows = [Note({"start": f"L_{r[0]:04X}", "bank": r[1], "volume": r[2], "channel_priority": r[3],
                      "player_priority": r[4], "player": r[5]}, str(i)) for i, r in enumerate(records)]
        return {"format": self.name, "version": version, "sequences": rows, "file": "sequence.txt"}, \
            {"sequence.txt": ("\n".join(lines) + "\n").encode()}

    def encode(self, doc, files):
        name = doc.get("file")
        if name not in files:
            raise DataError(f"file: no sequence text {name!r}")
        try:
            text = files[name].decode("utf-8")
        except UnicodeDecodeError as e:
            raise DataError(f"{name}: not UTF-8 text") from e
        rows, labels, at = [], {}, 0
        for n, line in enumerate(text.splitlines(), 1):
            line = line.split(";", 1)[0].strip()
            if not line:
                continue
            if line.endswith(":"):
                labels[line[:-1]] = at
                continue
            parsed = seq_parse(line, f"{name}:{n}")
            rows.append((n, parsed))
            at += len(seq_bytes(parsed, {}, f"{name}:{n}", sizing=True))
        body = b"".join(seq_bytes(p, labels, f"{name}:{n}") for n, p in rows)
        seqs = items_of(doc, "sequences")
        offset = 0x20 + self.RECORD * len(seqs)
        body += bytes(-(offset + len(body)) % 4)
        table = bytearray()
        for i, r in enumerate(seqs):
            if not isinstance(r, dict) or r.get("start") not in labels:
                raise DataError(f"sequences[{i}]: start (a label of {name}), bank, volume, channel_priority, "
                                f"player_priority, player")
            try:
                table += struct.pack("<IHBBBBH", labels[r["start"]], *(int(r[k]) for k in (
                    "bank", "volume", "channel_priority", "player_priority", "player")), 0)
            except (KeyError, TypeError, ValueError, struct.error) as e:
                raise DataError(f"sequences[{i}]: {e}") from e
        return file_header(b"SSAR", int(doc.get("version", 0x100)), offset + len(body), 1) + b"DATA" + \
            struct.pack("<III", offset - 0x10 + len(body), offset, len(seqs)) + bytes(table) + body


def seq_text(c: list) -> str:
    words = ["if"] if "if" in c else []
    cmd_at = next(i for i, v in enumerate(c) if isinstance(v, int))
    cmd = c[cmd_at]
    args = []
    for v in c[cmd_at + 1:]:
        if isinstance(v, tuple):
            args.append(f"random({v[1]},{v[2]})" if v[0] == "random" else f"var({v[1]})")
        else:
            args.append(str(v))
    if cmd < 0x80:
        words += ["note", str(cmd)]
    else:
        words.append(SEQ_NAMES.get(cmd, f"cmd_{cmd:02X}"))
    if cmd in (0x93, 0x94, 0x95):
        args[-1] = f"L_{int(args[-1]):04X}"
    return " ".join(words + args)


def seq_parse(line: str, where: str) -> list:
    words = line.split()
    prefixes = []
    if words and words[0] == "if":
        prefixes.append(PREFIX_IF)
        words = words[1:]
    if not words:
        raise DataError(f"{where}: no command")
    if words[0] == "note":
        if len(words) < 2 or not words[1].isdigit() or int(words[1]) > 127:
            raise DataError(f"{where}: note <key 0..127> <velocity> <length>")
        cmd, args = int(words[1]), words[2:]
    elif words[0] in SEQ_IDS:
        cmd, args = SEQ_IDS[words[0]], words[1:]
    elif words[0].startswith("cmd_"):
        try:
            cmd = int(words[0][4:], 16)
        except ValueError as e:
            raise DataError(f"{where}: {words[0]!r}") from e
        args = words[1:]
    else:
        raise DataError(f"{where}: no command {words[0]!r}")
    return [prefixes, cmd, args]


def seq_bytes(parsed: list, labels: dict[str, int], where: str, sizing: bool = False) -> bytes:
    prefixes, cmd, args = parsed
    before, last = seq_args(cmd)
    kinds = before + ([last] if last else [])
    if len(args) != len(kinds):
        raise DataError(f"{where}: {len(kinds)} argument(s), not {len(args)}")
    out = bytearray(prefixes)
    tail = b""
    for i, (kind, word) in enumerate(zip(kinds, args, strict=True)):
        if i == len(before) and (word.startswith("random(") or word.startswith("var(")):
            inner = word[word.index("(") + 1:-1].split(",")
            try:
                values = [int(v) for v in inner]
            except ValueError as e:
                raise DataError(f"{where}: {word!r}") from e
            if word.startswith("random(") and len(values) == 2:
                out.append(PREFIX_RANDOM)
                tail += struct.pack("<hh", *values)
            elif word.startswith("var(") and len(values) == 1:
                out.append(PREFIX_VAR)
                tail += bytes([values[0] & 0xFF])
            else:
                raise DataError(f"{where}: random(<min>,<max>) or var(<variable>), not {word!r}")
            continue
        if kind == "u24" and word.startswith("L_"):
            value = 0 if sizing else labels.get(word)
            if value is None:
                raise DataError(f"{where}: no label {word}")
        else:
            try:
                value = int(word, 0)
            except ValueError as e:
                raise DataError(f"{where}: {word!r} is not a number") from e
        tail += typed_bytes(value, kind)
    return bytes(out) + bytes([cmd]) + tail
