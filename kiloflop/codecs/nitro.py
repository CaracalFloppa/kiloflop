"""The frame around Nintendo's resource files: pictures (NCLR, NCBR, NCER, NANR), 3D models and their textures and
animations (NSBMD, NSBTX, NSBCA, ...), and the sound files in sound/.

    0x00  signature             four letters: "BMD0", or for a picture "RLCN", which is NCLR from back to front
    0x04  u16 0xFEFF            says which byte of a number comes first
    0x06  u16 version
    0x08  u32 file size
    0x0C  u16 0x10              the size of this header
    0x0E  u16 number of blocks
    0x10  u32 for each block    where it is. Only the 3D files have this
          the blocks            each a signature, a u32 size that includes these 8 bytes, and its contents
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

from .base import DataError

HEADER = struct.Struct("<4sHHIHH")
BLOCK_HEADER = struct.Struct("<4sI")
BYTE_ORDER = 0xFEFF
SIGNATURES_2D = {b"RLCN", b"RGCN", b"RECN", b"RNAN", b"NCCG"}       # NCCG is an editor's file
SIGNATURES_3D = {b"BMD0", b"BTX0", b"BCA0", b"BTA0", b"BTP0", b"BMA0", b"BVA0", b"BPA0"}


@dataclass
class NitroFile:
    signature: str
    version: int
    offset_table: bool                  # whether the header is followed by the place of each block
    blocks: list[tuple[str, bytes]] = field(default_factory=list)


def is_nitro(data: bytes) -> bool:
    """Whether this is a picture or a 3D file. Sound files have formats of their own in sound/."""
    return data[:4] in SIGNATURES_2D | SIGNATURES_3D and data[4:6] == BYTE_ORDER.to_bytes(2, "little")


def encode(file: NitroFile) -> bytes:
    start = HEADER.size + (4 * len(file.blocks) if file.offset_table else 0)
    places, body = [], bytearray()
    for signature, contents in file.blocks:
        places.append(start + len(body))
        body += BLOCK_HEADER.pack(signature_bytes(signature), BLOCK_HEADER.size + len(contents)) + contents
    header = HEADER.pack(signature_bytes(file.signature), BYTE_ORDER, file.version, start + len(body), HEADER.size,
                         len(file.blocks))
    return header + (struct.pack(f"<{len(places)}I", *places) if file.offset_table else b"") + body


def decode(data: bytes, where: str = "") -> NitroFile:
    if len(data) < HEADER.size:
        raise DataError(f"{where}: this is too short for a NITRO file")
    signature, _, version, _, _, block_count = HEADER.unpack_from(data)
    file = NitroFile(signature.decode("latin-1"), version, signature in SIGNATURES_3D)
    at = HEADER.size + (4 * block_count if file.offset_table else 0)
    for _ in range(block_count):
        if at + BLOCK_HEADER.size > len(data):
            break
        signature, size = BLOCK_HEADER.unpack_from(data, at)
        file.blocks.append((signature.decode("latin-1"), data[at + BLOCK_HEADER.size:at + size]))
        at += max(size, BLOCK_HEADER.size)
    if encode(file) != data:
        raise DataError(f"{where}: this is not a NITRO file, or its blocks do not follow each other")
    return file


def signature_bytes(signature: str) -> bytes:
    raw = signature.encode("latin-1", "replace")
    if len(raw) != 4:
        raise DataError(f"a signature has four letters, not {signature!r}")
    return raw
