"""Indexed PNG pictures, the editable form of a game's graphics: a pixel is its palette index, so a picture saved
by an image editor in indexed mode builds back to the same bytes. Written and read with the standard library
(zlib) only: palette pictures (colour type 3) of 1, 2, 4 or 8 bits, not interlaced; any of the five row filters
on reading. Pictures whose colours are their own (a direct-colour texture) are 8-bit RGBA (colour type 6)."""

from __future__ import annotations

import struct
import zlib

from .base import DataError

SIGNATURE = b"\x89PNG\r\n\x1a\n"


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def grey_ramp(count: int) -> list[tuple[int, int, int]]:
    """`count` greys from black to white: the palette of a picture whose own palette is in another file."""
    return [(v, v, v) for v in (i * 255 // max(count - 1, 1) for i in range(count))]


def write(width: int, height: int, pixels: bytes | bytearray, depth: int,
          palette: list[tuple[int, int, int]], transparent: int | None = None) -> bytes:
    """A PNG of `pixels` (one byte a pixel, row by row) at `depth` bits a pixel (1, 2, 4 or 8) with `palette`;
    `transparent`, a palette index drawn see-through (index 0 of a sprite's palette)."""
    if len(pixels) != width * height:
        raise DataError(f"png: {len(pixels)} pixels for {width}x{height}")
    per = 8 // depth
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter: none
        row = pixels[y * width:(y + 1) * width]
        if depth == 8:
            raw += row
            continue
        for x in range(0, width, per):
            b = 0
            for k, v in enumerate(row[x:x + per]):
                b |= v << (8 - depth * (k + 1))
            raw.append(b)
    out = SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, 3, 0, 0, 0))
    out += chunk(b"PLTE", b"".join(bytes(c) for c in palette))
    if transparent is not None:
        out += chunk(b"tRNS", bytes([255] * transparent + [0]))
    out += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    return out + chunk(b"IEND", b"")


def write_rgba(width: int, height: int, rgba: bytes | bytearray) -> bytes:
    """A PNG of `rgba` (four bytes a pixel: red, green, blue, alpha; row by row)."""
    if len(rgba) != width * height * 4:
        raise DataError(f"png: {len(rgba)} bytes for {width}x{height} RGBA pixels")
    raw = b"".join(b"\0" + bytes(rgba[y * width * 4:(y + 1) * width * 4]) for y in range(height))
    return SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def read_rgba(data: bytes, where: str = "png") -> tuple[int, int, bytes]:
    """(width, height, the pixels as red, green, blue, alpha bytes) of an 8-bit RGBA PNG."""
    width, height, depth, colour, rows, _palette = decode(data, where)
    if (depth, colour) != (8, 6):
        raise DataError(f"{where}: save it as 8-bit RGBA (colour type {colour}, {depth} bits)")
    return width, height, rows


def read(data: bytes, where: str = "png") -> tuple[int, int, bytes, list[tuple[int, int, int]]]:
    """(width, height, the pixels' palette indexes row by row, the palette) of an indexed PNG."""
    width, height, depth, colour, rows, palette = decode(data, where)
    if colour != 3:
        raise DataError(f"{where}: save it as an indexed (palette) picture: the pixels are palette indexes "
                        f"(colour type {colour})")
    if depth == 8:
        return width, height, rows, palette
    stride = (width * depth + 7) // 8
    per, mask = 8 // depth, (1 << depth) - 1
    out = bytearray()
    for y in range(height):
        line = rows[y * stride:(y + 1) * stride]
        for x in range(width):
            out.append(line[x // per] >> (8 - depth * (x % per + 1)) & mask)
    return width, height, bytes(out), palette


def decode(data: bytes, where: str) -> tuple[int, int, int, int, bytes, list[tuple[int, int, int]]]:
    """(width, height, bit depth, colour type, the rows unfiltered back to back, the palette) of a PNG that is
    not interlaced."""
    if not data.startswith(SIGNATURE):
        raise DataError(f"{where}: not a PNG picture")
    at, ihdr, idat, palette = 8, None, bytearray(), []
    while at + 8 <= len(data):
        n, kind = struct.unpack_from(">I4s", data, at)
        body = data[at + 8:at + 8 + n]
        at += 12 + n
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            palette = [tuple(body[i:i + 3]) for i in range(0, len(body) - 2, 3)]
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
    if ihdr is None:
        raise DataError(f"{where}: no IHDR")
    width, height, depth, colour, _comp, _filt, interlace = ihdr
    if interlace or (colour, depth) not in {(3, 1), (3, 2), (3, 4), (3, 8), (6, 8)}:
        raise DataError(f"{where}: save it not interlaced, as an indexed (palette) picture (colour type {colour}, "
                        f"interlace {interlace})")
    raw = zlib.decompress(bytes(idat))
    bpp = 4 if colour == 6 else 1
    stride = (width * depth * bpp + 7) // 8
    out = bytearray()
    prev = bytearray(stride)
    for y in range(height):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 0xFF
            elif f == 2:
                line[i] = (line[i] + b) & 0xFF
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 0xFF
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
            elif f != 0:
                raise DataError(f"{where}: row filter {f}")
        prev = line
        out += line
    return width, height, depth, colour, bytes(out), palette
