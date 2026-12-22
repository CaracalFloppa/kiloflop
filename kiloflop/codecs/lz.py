"""LZ77 compression as the DS BIOS reads it (type 0x10, swi LZ77UnCompReadByCallback; the SDK's MI_UncompressLZ8,
CX_UncompressLZ).

    0x00  u8  type        0x10
    0x01  u24 size        the uncompressed size
    0x04  blocks: a flag byte, then 8 items, the flag's top bit first: 0 a literal byte, 1 a copy of 3..18 bytes
          from 1..4096 bytes back (two bytes, big-endian: (length - 3) << 12 | (distance - 1))

Nintendo's compressors are greedy: at each position they take the longest earlier match (3..18 bytes, within 4096
bytes), or else a literal, and no copy reaches just one byte back. Of equally long matches, some take the nearest and
others the farthest. `compress` does either (`farthest`), so that an unedited file compresses back to the same bytes."""

from __future__ import annotations

import bisect

from .base import DataError

TYPE = 0x10
WINDOW = 4096
MIN_MATCH, MAX_MATCH = 3, 18
MIN_DISTANCE = 2


def decompress(data: bytes) -> tuple[bytes, int]:
    """The uncompressed bytes and how many bytes of `data` the stream used."""
    if len(data) < 4 or data[0] != TYPE:
        raise DataError("not an LZ77 (0x10) stream")
    size = data[1] | data[2] << 8 | data[3] << 16
    out = bytearray()
    i = 4
    try:
        while len(out) < size:
            flags = data[i]
            i += 1
            for bit in range(8):
                if len(out) >= size:
                    break
                if flags & (0x80 >> bit):
                    x = data[i] << 8 | data[i + 1]
                    i += 2
                    length, distance = (x >> 12) + MIN_MATCH, (x & 0xFFF) + 1
                    if distance > len(out):
                        raise DataError(f"LZ77: a copy from {distance} bytes back at {len(out)}")
                    for _ in range(length):
                        out.append(out[-distance])
                else:
                    out.append(data[i])
                    i += 1
    except IndexError:
        raise DataError("LZ77: the stream ends early") from None
    return bytes(out[:size]), i


# The last streams made: decoding a file compresses it to prove it, and its build compresses it again.
_made: dict[tuple[bytes, bool], bytes] = {}


def remember(data: bytes, farthest: bool, stream: bytes) -> bytes:
    if len(_made) >= 16:
        _made.clear()
    _made[data, farthest] = stream
    return stream


def compress(data: bytes, farthest: bool = False) -> bytes:
    """`data` compressed the way Nintendo's compressors do it (see the module comment): of equally long matches the
    nearest, or with `farthest` the farthest."""
    made = _made.get((data, farthest))
    return made if made is not None else remember(data, farthest, run(data, farthest, None))


def compresses_to(data: bytes, stream: bytes, farthest: bool) -> bool:
    """Whether compress(data, farthest) is `stream`, stopping at the first byte that differs."""
    if run(data, farthest, stream) != stream:
        return False
    remember(data, farthest, stream)
    return True


def run(data: bytes, farthest: bool, expect: bytes | None) -> bytes:
    """The compressor; with `expect`, it stops early (returning what it has) once its output departs from it."""
    if len(data) >= 1 << 24:
        raise DataError("LZ77: 16 MiB or more does not fit the header's size")
    n = len(data)
    out = bytearray([TYPE, n & 0xFF, n >> 8 & 0xFF, n >> 16 & 0xFF])
    chains: dict[bytes, list[int]] = {}
    p = 0
    flag_at, bit = 0, 8
    checked = 0
    while p < n:
        if bit == 8:
            if expect is not None and out[checked:] != expect[checked:len(out)]:
                return bytes(out)  # a finished group differs: not the stream expected
            checked = len(out)
            flag_at, bit = len(out), 0
            out.append(0)
        best_len = best_dist = 0
        key = data[p:p + MIN_MATCH]
        limit = min(MAX_MATCH, n - p)
        if len(key) == MIN_MATCH:
            chain = chains.get(key, [])
            # The candidates in the window, MIN_DISTANCE..WINDOW back; the first of the longest found wins: search
            # from the nearest, or from the farthest.
            lo, hi = bisect.bisect_left(chain, p - WINDOW), bisect.bisect_right(chain, p - MIN_DISTANCE)
            for k in (range(lo, hi) if farthest else range(hi - 1, lo - 1, -1)):
                q = chain[k]
                if best_len and data[q + best_len] != data[p + best_len]:
                    continue  # cannot be longer than the best so far
                dist = p - q
                length = MIN_MATCH
                while length < limit and data[q + length] == data[p + length]:
                    length += 1
                if length > best_len:
                    best_len, best_dist = length, dist
                    if length == limit:
                        break
        step = best_len if best_len >= MIN_MATCH else 1
        if step > 1:
            out[flag_at] |= 0x80 >> bit
            x = (best_len - MIN_MATCH) << 12 | (best_dist - 1)
            out += bytes([x >> 8, x & 0xFF])
        else:
            out.append(data[p])
        bit += 1
        for q in range(p, p + step):
            k = data[q:q + MIN_MATCH]
            if len(k) == MIN_MATCH:
                chain = chains.setdefault(k, [])
                chain.append(q)
                if len(chain) > 2 * WINDOW:  # positions out of the window can go
                    del chain[:len(chain) - WINDOW]
        p += step
    return bytes(out)
