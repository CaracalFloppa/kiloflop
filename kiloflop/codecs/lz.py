"""LZ77 compression, as the DS's own code in its ROM undoes it (LZ77UnComp).

    0x00  u8 0x10, u24 size of the data
    0x04  groups            a byte of flags, then 8 items, the first for the highest flag:
                            0  a byte of the data
                            1  two bytes, u4 length - 3 and u12 distance - 1: a copy of 3 to 18 bytes that came up to
                               4096 bytes earlier

Nintendo's compressors take the longest copy they can at every place, and never one from just 1 byte back. When several
are equally long, some take the nearest and others the farthest. `farthest` says which, and so a file compresses to the
very same bytes again.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterator
from functools import lru_cache

from .base import DataError

TYPE = 0x10
SHORTEST, LONGEST = 3, 18
NEAREST, FARTHEST = 2, 4096


def decompress(data: bytes) -> tuple[bytes, int]:
    """The data, and how many bytes it took."""
    if len(data) < 4 or data[0] != TYPE:
        raise DataError("LZ77: this is not compressed with LZ77")
    size = int.from_bytes(data[1:4], "little")
    result, at = bytearray(), 4
    try:
        while len(result) < size:
            flags = data[at]
            at += 1
            for bit in range(7, -1, -1):
                if len(result) >= size:
                    break
                if flags >> bit & 1:
                    copy = data[at] << 8 | data[at + 1]
                    at += 2
                    length, distance = (copy >> 12) + SHORTEST, (copy & 0xFFF) + 1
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


@lru_cache(16)                          # decoding a file compresses it once to prove it, and building it once more
def compress(data: bytes, farthest: bool = False) -> bytes:
    return b"".join(groups(data, farthest))


def compresses_to(data: bytes, expected: bytes, farthest: bool) -> bool:
    """Whether `compress` gives `expected`. This stops at the first group that is different."""
    at = 0
    for group in groups(data, farthest):
        if not expected.startswith(group, at):
            return False
        at += len(group)
    return at == len(expected)


def groups(data: bytes, farthest: bool) -> Iterator[bytes]:
    """The compressed data, piece by piece."""
    if len(data) >= 1 << 24:
        raise DataError("LZ77: the data can't be 16 MB or larger")
    yield bytes([TYPE]) + len(data).to_bytes(3, "little")
    places = defaultdict(list)                          # three bytes -> all places so far where the data has them
    at = 0
    while at < len(data):
        flags, items = 0, bytearray()
        for bit in range(7, -1, -1):
            length, distance = longest_copy(data, at, places.get(data[at:at + SHORTEST], ()), farthest)
            if length:
                flags |= 1 << bit
                items += ((length - SHORTEST) << 12 | distance - 1).to_bytes(2, "big")
            else:
                length = 1
                items.append(data[at])
            for place in range(at, at + length):
                places[data[place:place + SHORTEST]].append(place)
            at += length
            if at >= len(data):
                break
        yield bytes([flags]) + items


def longest_copy(data: bytes, at: int, places: list[int], farthest: bool) -> tuple[int, int]:
    """The length and distance of the best copy for `at`, or zeros. `places` are those with the same first bytes."""
    limit = min(LONGEST, len(data) - at)
    best = best_place = 0
    first, last = bisect_left(places, at - FARTHEST), bisect_right(places, at - NEAREST)
    for index in range(first, last) if farthest else range(last - 1, first - 1, -1):
        place = places[index]
        if best and data[place + best] != data[at + best]:
            continue                                    # it can't be longer than the best one so far
        length = SHORTEST
        while length < limit and data[place + length] == data[at + length]:
            length += 1
        if length > best:
            best, best_place = length, place
            if length == limit:
                break
    return (best, at - best_place) if best else (0, 0)
