"""WAV sound files, the editable form of a game's sounds: 8-bit and 16-bit PCM, and IMA ADPCM, whose one block is
the DS's ADPCM as it is (a 4-byte header: the first sample, s16, and the step index, then 4-bit samples, the low
nibble first), so audio editors open the game's own bytes. Written and read with the standard library only."""

from __future__ import annotations

import struct

from .base import DataError

PCM, IMA_ADPCM = 1, 0x11


def fits_one_block(size: int) -> bool:
    """Whether `size` bytes of ADPCM fit one IMA ADPCM block (its size and sample count are u16 fields)."""
    return 4 <= size and (size - 4) * 2 + 1 <= 0xFFFF


def write(rate: int, bits: int, data: bytes, adpcm: bool = False) -> bytes:
    """A mono WAV of `data`: PCM samples of `bits` (8: unsigned, as WAV keeps them; 16: signed), or with `adpcm`
    one IMA ADPCM block (4 bits a sample after its 4-byte header)."""
    if adpcm:
        samples = (len(data) - 4) * 2 + 1 if len(data) >= 4 else 0
        fmt = struct.pack("<HHIIHHHH", IMA_ADPCM, 1, rate, rate * len(data) // max(samples, 1), len(data), 4, 2,
                          samples)
        body = b"fmt " + struct.pack("<I", len(fmt)) + fmt
        body += b"fact" + struct.pack("<II", 4, samples)
    else:
        fmt = struct.pack("<HHIIHH", PCM, 1, rate, rate * bits // 8, bits // 8, bits)
        body = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(data)) + data + bytes(len(data) % 2)
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body


def read(data: bytes, where: str = "wav") -> tuple[str, int, bytes]:
    """(kind, sample rate, sample bytes) of a mono WAV: kind "pcm8" (the bytes as WAV keeps them, unsigned),
    "pcm16" or "adpcm" (one IMA ADPCM block)."""
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise DataError(f"{where}: not a WAV file")
    at, fmt, samples = 12, None, None
    while at + 8 <= len(data):
        kind, n = struct.unpack_from("<4sI", data, at)
        body = data[at + 8:at + 8 + n]
        if kind == b"fmt ":
            fmt = body
        elif kind == b"data":
            samples = body
        at += 8 + n + n % 2
    if fmt is None or samples is None:
        raise DataError(f"{where}: no fmt or data chunk")
    tag, channels, rate, _bps, align, bits = struct.unpack_from("<HHIIHH", fmt, 0)
    if channels != 1:
        raise DataError(f"{where}: {channels} channels; the DS's waves are mono")
    if tag == PCM and bits in (8, 16):
        return f"pcm{bits}", rate, samples
    if tag == IMA_ADPCM and bits == 4 and align == len(samples):
        return "adpcm", rate, samples
    raise DataError(f"{where}: save it as 8-bit or 16-bit PCM or as one IMA ADPCM block (format {tag:#x}, "
                    f"{bits} bits)")
