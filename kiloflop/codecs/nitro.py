"""The NITRO file container of the SDK's resource formats (NitroSystem's binary file header): the 2D resources
(NCLR palettes, NCBR characters, NCER cells, NANR cell animations) and the 3D ones (NSBMD models, NSBTX
textures, NSBCA / NSBTA / NSBTP / NSBMA animations); and the same container of NITRO-CHARACTER's own character
file, NCCG (`.ncg`).

    0x00  char signature[4]     RLCN, RGCN, RECN, RNAN (2D, stored reversed), BMD0, BTX0, BCA0, BTA0, BTP0, BMA0 (3D),
                                NCCG (NITRO-CHARACTER)
    0x04  u16 byte_order        0xFEFF
    0x06  u16 version
    0x08  u32 file_size
    0x0C  u16 header_size       0x10
    0x0E  u16 block_count
    0x10  3D files only: u32 block_offsets[block_count]
          the blocks, each {char signature[4]; u32 size (with these 8 bytes); data}, back to back

A file is rebuilt from its signature, version, whether it has the offset table, and its blocks (signature, data).
Decode refuses a file that does not rebuild that way."""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from .base import DataError

BYTE_ORDER = 0xFEFF
HEADER_SIZE = 0x10
SIGNATURES_2D = {b"RLCN", b"RGCN", b"RECN", b"RNAN"}
SIGNATURES_3D = {b"BMD0", b"BTX0", b"BCA0", b"BTA0", b"BTP0", b"BMA0", b"BVA0", b"BPA0"}
# NITRO-CHARACTER's own files (no offset table, as the 2D ones): its character file
SIGNATURES_NC = {b"NCCG"}


@dataclass
class NitroFile:
    signature: str
    version: int
    offset_table: bool
    blocks: list[tuple[str, bytes]] = field(default_factory=list)


def is_nitro(data: bytes) -> bool:
    return len(data) >= HEADER_SIZE and data[:4] in SIGNATURES_2D | SIGNATURES_3D | SIGNATURES_NC and \
        struct.unpack_from("<H", data, 4)[0] == BYTE_ORDER


def encode(f: NitroFile) -> bytes:
    n = len(f.blocks)
    at = HEADER_SIZE + (4 * n if f.offset_table else 0)
    offsets, body = [], bytearray()
    for sig, data in f.blocks:
        raw = sig.encode("latin-1")
        if len(raw) != 4:
            raise DataError(f"block signature {sig!r}: four characters")
        offsets.append(at + len(body))
        body += raw + struct.pack("<I", 8 + len(data)) + data
    head = struct.pack("<4sHHIHH", f.signature.encode("latin-1"), BYTE_ORDER, f.version,
                       at + len(body), HEADER_SIZE, n)
    if f.offset_table:
        head += struct.pack(f"<{n}I", *offsets)
    return head + bytes(body)


def decode(data: bytes, where: str = "") -> NitroFile:
    if not is_nitro(data):
        raise DataError(f"{where}: not a NITRO resource file")
    sig, _bom, version, _size, _hsize, n = struct.unpack_from("<4sHHIHH", data, 0)
    table = sig in SIGNATURES_3D
    at = HEADER_SIZE + (4 * n if table else 0)
    out = NitroFile(sig.decode("latin-1"), version, table)
    for i in range(n):
        if at + 8 > len(data):
            raise DataError(f"{where}: block {i} runs past the end")
        bsig, size = struct.unpack_from("<4sI", data, at)
        if size < 8 or at + size > len(data):
            raise DataError(f"{where}: block {i} has a bad size")
        out.blocks.append((bsig.decode("latin-1"), data[at + 8:at + size]))
        at += size
    if encode(out) != data:
        raise DataError(f"{where}: the file is not its blocks back to back")
    return out
