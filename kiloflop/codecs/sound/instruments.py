"""Instrument banks (.sbnk): which wave an instrument plays for which key, and how it starts and fades."""
from __future__ import annotations

import struct

from ..base import Codec, DataError, items_of
from ..yamlout import Note
from .header import file_header, read_header, u32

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
