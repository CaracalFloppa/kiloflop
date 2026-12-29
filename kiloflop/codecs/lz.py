"""LZ77 compression, as the DS's own code in its ROM undoes it (LZ77UnComp), and the longer form that NitroSDK added.

    0x00  u8 type, u24 size of the data
    0x04  groups            a byte of flags, then 8 items, the first for the highest flag:
                            0  a byte of the data
                            1  a copy of what came up to 4096 bytes earlier: its length and u12 distance - 1

The two types differ in how they write the length of a copy, all in big-endian order:

    0x10                    u4 length - 3                       3 to 18 bytes
    0x11                    u4 length - 1, from 2 on            3 to 16
                            u4 0, u8 length - 0x11              17 to 272
                            u4 1, u16 length - 0x111            273 to 65808

Nintendo's compressors take the longest copy they can at every place, and never one from just 1 byte back. When several
are equally long, some take the nearest and others the farthest. `farthest` says which, and so a file compresses to the
very same bytes again.
"""
from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from .base import DataError

TYPE, LONGER_TYPE = 0x10, 0x11         # the types. A compressed file starts with its own
SHORTEST = 3
LONGEST = {TYPE: 18, LONGER_TYPE: 0x111 + 0xFFFF}
NEAREST, FARTHEST = 2, 4096


def decompress(data: bytes) -> tuple[bytes, int]:
    """The data, and how many bytes it took."""
    if len(data) < 4 or data[0] not in LONGEST:
        raise DataError("LZ77: this is not compressed with LZ77")
    kind, size = data[0], int.from_bytes(data[1:4], "little")
    result, at = bytearray(), 4
    try:
        while len(result) < size:
            flags = data[at]
            at += 1
            for bit in range(7, -1, -1):
                if len(result) >= size:
                    break
                if flags >> bit & 1:
                    length, distance, at = read_copy(data, at, kind)
                    if distance > len(result):
                        raise DataError(f"LZ77: a copy from before the start of the data, at {len(result):#x}")
                    for _ in range(length):             # one by one, because it may copy what it has just written
                        result.append(result[-distance])
                else:
                    result.append(data[at])
                    at += 1
    except IndexError:
        raise DataError("LZ77: the data ends too early") from None
    return bytes(result[:size]), at


def read_copy(data: bytes, at: int, kind: int) -> tuple[int, int, int]:
    """The length and distance of a copy, and where the next item is."""
    first = data[at] >> 4
    if kind == TYPE:
        length = first + 3
    elif first == 0:
        length, at = (data[at] << 4 | data[at + 1] >> 4) + 0x11, at + 1
    elif first == 1:
        length, at = ((data[at] & 15) << 12 | data[at + 1] << 4 | data[at + 2] >> 4) + 0x111, at + 2
    else:
        length = first + 1
    return length, ((data[at] & 15) << 8 | data[at + 1]) + 1, at + 2


def write_copy(length: int, distance: int, kind: int) -> bytes:
    if kind == TYPE:
        head, size = length - 3, 2
    elif length < 0x11:
        head, size = length - 1, 2
    elif length < 0x111:
        head, size = length - 0x11, 3
    else:
        head, size = 1 << 16 | length - 0x111, 4
    return (head << 12 | distance - 1).to_bytes(size, "big")


@lru_cache(16)                          # decoding a file compresses it once to prove it, and building it once more
def compress(data: bytes, farthest: bool = False, kind: int = TYPE) -> bytes:
    return b"".join(groups(data, farthest, kind))


def compresses_to(data: bytes, expected: bytes, farthest: bool) -> bool:
    """Whether `compress` gives `expected`, a file that `decompress` has read. This stops at the first group that is
    different."""
    at = 0
    for group in groups(data, farthest, expected[0]):
        if not expected.startswith(group, at):
            return False
        at += len(group)
    return at == len(expected)


def groups(data: bytes, farthest: bool, kind: int) -> Iterator[bytes]:
    """The compressed data, piece by piece."""
    if len(data) >= 1 << 24:
        raise DataError("LZ77: the data can't be 16 MB or larger")
    yield bytes([kind]) + len(data).to_bytes(3, "little")
    at = 0
    while at < len(data):
        flags, items = 0, bytearray()
        for bit in range(7, -1, -1):
            length, distance = longest_copy(data, at, farthest, LONGEST[kind])
            if length:
                flags |= 1 << bit
                items += write_copy(length, distance, kind)
            else:
                length = 1
                items.append(data[at])
            at += length
            if at >= len(data):
                break
        yield bytes([flags]) + items


def longest_copy(data: bytes, at: int, farthest: bool, longest: int) -> tuple[int, int]:
    """The length and distance of the best copy for `at`, or zeros."""
    limit = min(longest, len(data) - at)
    first, last = max(at - FARTHEST, 0), at - NEAREST           # where a copy can start
    best, best_place = SHORTEST - 1, 0
    while best < limit:
        # The next place with one byte more than the best one so far. `find` is much quicker than a loop over places.
        find = data.find if farthest else data.rfind
        place = find(data[at:at + best + 1], first, max(last + best + 1, 0))
        if place < 0:
            break
        best += 1
        while best < limit and data[place + best] == data[at + best]:
            best += 1
        best_place = place
        if farthest:
            first = place + 1
        else:
            last = place - 1
    return (best, at - best_place) if best >= SHORTEST else (0, 0)
