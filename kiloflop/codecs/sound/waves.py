"""Recorded sounds: wave archives (.swar) and streams (.strm). Their samples become WAV files.

A wave archive's table (see file.py) says where each wave is. A wave is a `WAVE` record and then its samples: 8 or 16
bits each (PCM), or ADPCM (../wav.py says how that looks). `loop_start` and `loop_length`, the part that is repeated,
count in units of 4 bytes.

A WAV can't hold an ADPCM wave of more than 65,535 samples. Such a wave becomes one of 16 bits, with the step index that
its ADPCM starts with in the YAML: `adpcm_index`. The build makes ADPCM of it again, and of any other sound of 16 bits
that has an `adpcm_index`. In case that wouldn't give the original's bytes, those are kept as `wave_000.adpcm.raw`.

A stream is a longer sound, which the game loads a bit at a time while it plays:

    HEAD    the `STREAM_HEAD` record, then 32 zero bytes
    DATA    the samples, in blocks that all have the same size but for the last
"""
from __future__ import annotations

import struct

from .. import wav
from ..base import Codec, DataError, file_of, rows_of
from ..record import Choice, Flag, Number, Reserved, read_record, record_size, write_record
from .file import TABLE_AT, read_file, read_table, write_file, write_table

WAVE = (Choice("format", {0: "pcm8", 1: "pcm16", 2: "adpcm"}), Flag("loop"), Number("rate", 2), Number("timer", 2),
        Number("loop_start", 2), Number("loop_length", 4))
STREAM_HEAD = (Choice("format", {0: "pcm8"}), Flag("loop"), Number("channels"), Reserved(1), Number("rate", 2),
               Number("timer", 2), Number("loop_offset", 4), Number("samples", 4), Number("data_at", 4),
               Number("blocks", 4), Number("block_size", 4), Number("block_samples", 4), Number("last_size", 4),
               Number("last_samples", 4))
OTHER_SIGN = bytes(byte ^ 0x80 for byte in range(256))      # samples of 8 bits have a sign on the DS, and none in a WAV


class WaveArchive(Codec):
    name = "swar"
    page = "sound_files"
    media = True
    title = "Wave archive: the waves as WAV files"

    def decode(self, data):
        version, table = read_table(data, "SWAR")
        starts = [*table, len(data)]
        if starts != sorted(starts) or starts[0] != TABLE_AT + 4 * len(table):
            raise DataError("SWAR: the waves do not follow each other")
        rows, files = [], {}
        for number, (start, end) in enumerate(zip(table, starts[1:], strict=True)):
            row = read_record(WAVE, data, start)
            name, contents, note = wave_file(f"wave_{number:03d}", row.pop("format"), row.pop("rate"),
                                             data[start + record_size(WAVE):end])
            files[name] = contents
            rows.append({"file": name, **note, **row})
        return {"format": self.name, "version": version, "waves": rows}, files

    def encode(self, doc, files):
        rows = list(rows_of(doc, "waves"))
        table, waves = [], bytearray()
        for where, row in rows:
            contents = file_of(files, row.get("file"), f"{where}.file")
            if row["file"].endswith(".raw"):
                sound = {"format": "adpcm"}
            else:
                kind, rate, contents = samples_of(contents, row["file"], row.get("adpcm_index"))
                sound = {"format": kind, "rate": rate}
            table.append(TABLE_AT + 4 * len(rows) + len(waves))
            waves += write_record(WAVE, {"timer": 0, "loop_start": 0, "loop_length": 0, **row, **sound}, where)
            waves += contents
        return write_table("SWAR", doc, table, waves)


def wave_file(name: str, kind: str, rate: int, samples: bytes) -> tuple[str, bytes, dict]:
    """A wave as a file: its name, its contents, and what its row has to say about it."""
    if kind == "pcm8":
        samples = samples.translate(OTHER_SIGN)
    if kind != "adpcm" or wav.fits_one_block(len(samples)):
        return f"{name}.wav", wav.write(kind, rate, samples), {}
    if len(samples) > 4:
        values = adpcm_decode(samples)
        if adpcm_encode(values, samples[2]) == samples:
            return f"{name}.wav", wav.write("pcm16", rate, struct.pack(f"<{len(values)}h", *values)), \
                {"adpcm_index": samples[2]}
    return f"{name}.adpcm.raw", samples, {"rate": rate}


def samples_of(contents: bytes, where: str, adpcm_index: int | None = None) -> tuple[str, int, bytes]:
    """The kind, rate and samples of a WAV file, as the DS has them."""
    kind, rate, samples = wav.read(contents, where)
    if kind == "pcm8":
        samples = samples.translate(OTHER_SIGN)
    if kind == "pcm16" and adpcm_index is not None:
        values = struct.unpack(f"<{len(samples) // 2}h", samples[:len(samples) // 2 * 2])
        if adpcm_index not in range(len(ADPCM_STEPS)) or len(values) % 2 == 0:
            raise DataError(f"{where}: for ADPCM, the number of samples has to be odd, and adpcm_index from 0 to 88")
        return "adpcm", rate, adpcm_encode(values, adpcm_index)
    return kind, rate, samples


class Stream(Codec):
    name = "strm"
    page = "sound_files"
    media = True
    title = "Stream: the samples as a WAV file"

    def decode(self, data):
        version, (head, samples) = read_file(data, "STRM", "HEAD", "DATA")
        row = read_record(STREAM_HEAD, head)
        sound = samples[:row["samples"]].translate(OTHER_SIGN)
        files = {"stream.wav": wav.write("pcm8", row["rate"], sound)}
        doc = {"format": self.name, "version": version, "file": "stream.wav",
               **{key: row[key] for key in ("loop", "loop_offset", "timer", "block_samples", "reserved") if key in row}}
        if self.encode(doc, files) != data:
            raise DataError("STRM: Kiloflop reads only streams with one channel and samples of 8 bits")
        return doc, files

    def encode(self, doc, files):
        kind, rate, samples = samples_of(file_of(files, doc.get("file"), "file"), doc["file"])
        in_block = doc.get("block_samples")
        if kind != "pcm8":
            raise DataError(f"{doc['file']}: save this with samples of 8 bits")
        if not isinstance(in_block, int) or in_block <= 0:
            raise DataError("block_samples: this has to be a number above 0")
        blocks = max(1, -(-len(samples) // in_block))
        last = len(samples) - (blocks - 1) * in_block
        head = {"timer": 0, "loop_offset": 0, **doc, "format": kind, "channels": 1, "rate": rate,
                "samples": len(samples), "data_at": 0x68, "blocks": blocks, "block_size": in_block, "last_size": last,
                "last_samples": last}
        return write_file("STRM", doc, HEAD=write_record(STREAM_HEAD, head, "stream") + bytes(32),
                          DATA=samples + bytes(-len(samples) % 4))


# Each 4 bits of ADPCM say how far the next sample is from the one before, in steps. After a large move the steps get
# larger, and after a small one smaller.
ADPCM_STEPS = [7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80,
               88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544,
               598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749,
               3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635,
               13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767]
ADPCM_INDEX_CHANGES = [-1, -1, -1, -1, 2, 4, 6, 8]


def adpcm_next(sample: int, index: int, code: int) -> tuple[int, int]:
    """The sample that `code` leads to, and the index of its step. This is how the DS computes it, rounding included."""
    step = ADPCM_STEPS[index]
    change = (step >> 3) + (step >> 2) * (code & 1) + (step >> 1) * (code >> 1 & 1) + step * (code >> 2 & 1)
    sample = max(sample - change, -0x7FFF) if code & 8 else min(sample + change, 0x7FFF)
    return sample, min(max(index + ADPCM_INDEX_CHANGES[code & 7], 0), len(ADPCM_STEPS) - 1)


def adpcm_decode(data: bytes) -> list[int]:
    sample, index = struct.unpack_from("<hB", data)
    samples = [sample]
    for byte in data[4:]:
        for code in (byte & 0xF, byte >> 4):
            sample, index = adpcm_next(sample, index, code)
            samples.append(sample)
    return samples


def adpcm_encode(samples: list[int] | tuple[int, ...], index: int) -> bytes:
    """Compress with the code nearest below the difference at each step, as the usual programs do."""
    sample = max(samples[0], -0x7FFF)
    header = struct.pack("<hBB", sample, index, 0)
    codes = []
    for wanted in samples[1:]:
        code, left = 8 if wanted < sample else 0, abs(wanted - sample)
        for bit, part in ((4, ADPCM_STEPS[index]), (2, ADPCM_STEPS[index] >> 1), (1, ADPCM_STEPS[index] >> 2)):
            if left >= part:
                code |= bit
                left -= part
        sample, index = adpcm_next(sample, index, code)
        codes.append(code)
    return header + bytes(low | high << 4 for low, high in zip(codes[::2], codes[1::2], strict=True))
