"""What the sound files share: the header that each starts with (the SDK's SNDBinaryFileHeader), and small readers."""
from __future__ import annotations

import struct

from ..base import DataError


def u32(data: bytes, at: int) -> int:
    if at + 4 > len(data):
        raise DataError(f"sdat: reading 0x{at:x} runs past the end")
    return struct.unpack_from("<I", data, at)[0]


def align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def reserved(raw: bytes) -> dict:
    """Bytes the format reserves, kept only when not zero."""
    return {"reserved": raw.hex()} if raw.strip(b"\0") else {}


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
