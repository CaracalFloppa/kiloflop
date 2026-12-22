"""Recorded sounds: wave archives (.swar) and streams (.strm), whose samples decode to WAV files."""
from __future__ import annotations

import struct

from .. import wav
from ..base import Codec, DataError, items_of
from .header import file_header, read_header, reserved, u32

WAVE_FORMATS = ["pcm8", "pcm16", "adpcm"]  # SNDWaveParam.format (SND_WAVE_FORMAT_PCM8, _PCM16, _ADPCM)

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
