"""What sound files have around their contents. Each is a NITRO file (../nitro.py) with a block called DATA.

In wave archives and instrument banks, that block has a table of its parts:

    0x18  32 zero bytes, which the game uses while the file is loaded
    0x38  u32 number of parts
    0x3C  u32 for each part, which says where it is from the start of the file
"""
from __future__ import annotations

import struct

from .. import nitro
from ..base import DataError
from ..record import bytes_at, u32, u32s

CONTENTS_AT = 0x18
TABLE_AT = 0x3C


def read_file(data: bytes, signature: str, *block_names: str) -> tuple[int, list[bytes]]:
    """The file's version, and the contents of its blocks."""
    file = nitro.decode(data, signature)
    if file.signature != signature or [name for name, _ in file.blocks] != list(block_names):
        raise DataError(f"this is not a {signature} file with the blocks {', '.join(block_names)}")
    return file.version, [contents for _, contents in file.blocks]


def write_file(signature: str, doc: dict, **blocks: bytes) -> bytes:
    return nitro.encode(nitro.NitroFile(signature, int(doc.get("version", 0x100)), False, list(blocks.items())))


def read_table(data: bytes, signature: str) -> tuple[int, tuple[int, ...]]:
    """The file's version, and its table."""
    version, _ = read_file(data, signature, "DATA")
    if any(bytes_at(data, CONTENTS_AT, 32)):
        raise DataError(f"{signature}: the bytes that the game uses are not zero")
    return version, u32s(data, TABLE_AT, u32(data, TABLE_AT - 4))


def write_table(signature: str, doc: dict, table: list[int], parts: bytes) -> bytes:
    return write_file(signature, doc, DATA=struct.pack(f"<32xI{len(table)}I", len(table), *table) + parts)
