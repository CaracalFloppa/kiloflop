"""WAV files, for the sounds of a game: one channel, as samples of 8 or 16 bits (PCM), or as IMA ADPCM.

ADPCM has 4 bits a sample. The DS keeps it as one block: s16 the first sample, u8 a step index, u8 0, and then the
others, the lower half of a byte first. A WAV can hold the very same block, so an audio editor opens the game's own
bytes.
"""
from __future__ import annotations

import struct

from .base import DataError

PCM, IMA_ADPCM = 1, 0x11
FORMAT = struct.Struct("<HHIIHH")       # format, channels, rate, bytes a second, size of a block, bits a sample


def fits_one_block(size: int) -> bool:
    """Whether a WAV can hold an ADPCM sound of `size` bytes: it counts the samples of a block in 16 bits."""
    return size >= 4 and samples_in_block(size) <= 0xFFFF


def samples_in_block(size: int) -> int:
    return 2 * (size - 4) + 1


def write(kind: str, rate: int, samples: bytes) -> bytes:
    """A sound of the kind "pcm8", whose samples are unsigned in a WAV, "pcm16" or "adpcm"."""
    if kind == "adpcm":
        count = samples_in_block(len(samples))
        header = FORMAT.pack(IMA_ADPCM, 1, rate, rate * len(samples) // count, len(samples), 4) + \
            struct.pack("<HH", 2, count)
        chunks = chunk(b"fmt ", header) + chunk(b"fact", struct.pack("<I", count))
    else:
        size = {"pcm8": 1, "pcm16": 2}[kind]
        chunks = chunk(b"fmt ", FORMAT.pack(PCM, 1, rate, rate * size, size, 8 * size))
    return chunk(b"RIFF", b"WAVE" + chunks + chunk(b"data", samples))


def chunk(kind: bytes, contents: bytes) -> bytes:
    return kind + struct.pack("<I", len(contents)) + contents + bytes(len(contents) % 2)


def read(data: bytes, where: str = "wav") -> tuple[str, int, bytes]:
    """The kind of sound, its rate and its samples, as `write` takes them."""
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise DataError(f"{where}: this is not a WAV file")
    chunks, at = {}, 12
    while at + 8 <= len(data):
        name, size = struct.unpack_from("<4sI", data, at)
        chunks[name] = data[at + 8:at + 8 + size]
        at += 8 + size + size % 2
    if len(chunks.get(b"fmt ", b"")) < FORMAT.size or b"data" not in chunks:
        raise DataError(f"{where}: this WAV file is damaged")
    encoding, channel_count, rate, _, block_size, bits = FORMAT.unpack_from(chunks[b"fmt "])
    samples = chunks[b"data"]
    if channel_count != 1:
        raise DataError(f"{where}: save this with one channel (mono), not {channel_count}")
    if encoding == PCM and bits in (8, 16):
        return f"pcm{bits}", rate, samples
    if encoding == IMA_ADPCM and bits == 4 and block_size == len(samples):
        return "adpcm", rate, samples
    raise DataError(f"{where}: save this as PCM with 8 or 16 bits")
