"""PNG pictures, for the graphics of a game. A pixel of the DS is mostly a number, its color's index in a palette, and a
PNG can hold such numbers. So a picture that was edited and saved in this form ("indexed color") builds back as it is.

Kiloflop reads and writes PNGs of 1, 2, 4 or 8 bits with a palette, and those with red, green, blue and alpha of 8 bits
each (RGBA). The files are a signature and then chunks: u32 size, four letters, the contents, and a checksum, with the
numbers' highest byte first.
"""
from __future__ import annotations

import struct
import zlib

from .base import DataError

SIGNATURE = b"\x89PNG\r\n\x1a\n"
INDEXED, RGBA = 3, 6                    # what PNG calls the color type
Palette = list[tuple[int, int, int]]


def grey_ramp(count: int) -> Palette:
    """Greys from black to white: the palette of a picture whose own is in another file."""
    return [(index * 255 // max(count - 1, 1),) * 3 for index in range(count)]


def write(width: int, height: int, pixels: bytes | bytearray, depth: int, palette: Palette,
          transparent: int | None = None) -> bytes:
    """A picture of `depth` bits a pixel. `pixels` has a byte for each. The color `transparent` can't be seen."""
    if len(pixels) != width * height:
        raise DataError(f"png: {len(pixels)} pixels for a picture of {width}x{height}")
    in_a_byte = 8 // depth
    shifts = [8 - depth * (place + 1) for place in range(in_a_byte)]    # the first pixel is in the highest bits
    rows = [pixels[at:at + width] for at in range(0, width * height, width)] if width else []
    if depth < 8:
        rows = [bytes(sum(pixel << shift for pixel, shift in zip(row[at:at + in_a_byte], shifts, strict=False))
                      for at in range(0, width, in_a_byte)) for row in rows]
    chunks = chunk(b"PLTE", b"".join(map(bytes, palette)))
    if transparent is not None:
        chunks += chunk(b"tRNS", b"\xff" * transparent + b"\0")
    return with_frame(width, height, depth, INDEXED, chunks, rows)


def write_rgba(width: int, height: int, pixels: bytes | bytearray) -> bytes:
    if len(pixels) != 4 * width * height:
        raise DataError(f"png: {len(pixels)} bytes for a picture of {width}x{height} in RGBA")
    return with_frame(width, height, 8, RGBA, b"",
                      [pixels[at:at + 4 * width] for at in range(0, len(pixels), 4 * width)])


def with_frame(width: int, height: int, depth: int, color_type: int, chunks: bytes, rows: list) -> bytes:
    contents = b"".join(b"\0" + bytes(row) for row in rows)             # 0: no filter
    return SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color_type, 0, 0, 0)) + chunks + \
        chunk(b"IDAT", zlib.compress(contents, 9)) + chunk(b"IEND", b"")


def chunk(kind: bytes, contents: bytes) -> bytes:
    return struct.pack(">I", len(contents)) + kind + contents + struct.pack(">I", zlib.crc32(kind + contents))


def read(data: bytes, where: str = "png") -> tuple[int, int, bytes, Palette]:
    """Width, height, a byte with the color's index for each pixel, and the palette."""
    width, height, depth, color_type, rows, palette = decode(data, where)
    if color_type != INDEXED:
        raise DataError(f"{where}: save this with a palette (indexed color). It has colors of its own (RGBA)")
    shifts = range(8 - depth, -1, -depth)
    pixels = b"".join(bytes(byte >> shift & (1 << depth) - 1 for byte in row for shift in shifts)[:width]
                      for row in rows) if depth < 8 else b"".join(rows)
    return width, height, pixels, palette


def read_rgba(data: bytes, where: str = "png") -> tuple[int, int, bytes]:
    """Width, height, and four bytes for each pixel."""
    width, height, _, color_type, rows, _ = decode(data, where)
    if color_type != RGBA:
        raise DataError(f"{where}: save this with red, green, blue and alpha of 8 bits each (RGBA), not with a palette")
    return width, height, b"".join(rows)


def decode(data: bytes, where: str) -> tuple[int, int, int, int, list[bytes], Palette]:
    """Width, height, bits a pixel, color type, the bytes of each row, and the palette."""
    if not data.startswith(SIGNATURE):
        raise DataError(f"{where}: this is not a PNG picture")
    chunks, at = {}, len(SIGNATURE)
    while at + 8 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, at)
        chunks[kind] = chunks.get(kind, b"") + data[at + 8:at + 8 + size]
        at += size + 12
    if len(chunks.get(b"IHDR", b"")) != 13:
        raise DataError(f"{where}: this PNG picture is damaged")
    width, height, depth, color_type, _, _, interlaced = struct.unpack(">IIBBBBB", chunks[b"IHDR"])
    if interlaced or (color_type, depth) not in {(INDEXED, 1), (INDEXED, 2), (INDEXED, 4), (INDEXED, 8), (RGBA, 8)}:
        raise DataError(f"{where}: save this with a palette (indexed color) or as RGBA with 8 bits, and not interlaced")
    pixel_size = 4 if color_type == RGBA else 1
    try:
        rows = unfiltered(zlib.decompress(chunks.get(b"IDAT", b"")), (width * depth * pixel_size + 7) // 8, height,
                          pixel_size)
    except (zlib.error, IndexError):
        raise DataError(f"{where}: this PNG picture is damaged") from None
    colors = chunks.get(b"PLTE", b"")
    return width, height, depth, color_type, rows, [tuple(colors[at:at + 3]) for at in range(0, len(colors) - 2, 3)]


def unfiltered(contents: bytes, row_size: int, height: int, pixel_size: int) -> list[bytes]:
    """The rows as they are. In a file, each starts with the number of a filter, and its bytes are the differences from
    what the filter expects, by the bytes to the left, above, and above that one to the left."""
    rows, above = [], bytes(row_size)
    for start in range(0, height * (row_size + 1), row_size + 1):
        kind, row = contents[start], bytearray(contents[start + 1:start + 1 + row_size])
        if kind not in FILTERS or len(row) != row_size:
            raise IndexError
        if kind:
            expected = FILTERS[kind]
            for index in range(row_size):
                left, corner = (row[index - pixel_size], above[index - pixel_size]) if index >= pixel_size else (0, 0)
                row[index] = row[index] + expected(left, above[index], corner) & 0xFF
        above = bytes(row)
        rows.append(above)
    return rows


def paeth(left: int, above: int, corner: int) -> int:
    """The one of the three that is nearest to left + above - corner."""
    guess = left + above - corner
    return min((left, above, corner), key=lambda value: abs(guess - value))


FILTERS = {0: None, 1: lambda left, above, corner: left, 2: lambda left, above, corner: above,
           3: lambda left, above, corner: (left + above) // 2, 4: paeth}
