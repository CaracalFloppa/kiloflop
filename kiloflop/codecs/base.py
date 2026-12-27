"""What every codec shares: the interface, the error, and the DS's colors."""
from __future__ import annotations

import re
import struct
from collections.abc import Iterator, Mapping

from .yamlout import Note

SAFE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*")                 # a name that can be a file's on any system
SAFE_PATH = re.compile(rf"(?:{SAFE_NAME.pattern}/)*{SAFE_NAME.pattern}")


class DataError(ValueError):
    """A file that isn't laid out as its format says, or a document with a value that the file can't hold."""


class Codec:
    """One file format. `decode` turns a file into a document and the files that go beside it, such as pictures.
    `encode` turns the two back into the same bytes. A document holds only what YAML can: lists, mappings, numbers and
    text."""

    name = ""                           # the `format:` line of the document

    # Kiloflop itself doesn't use the rest. A game's own tools can list and check their codecs by it.
    title = ""                          # what such a file is, in a line for people
    page = ""                           # the name of the page that describes it, if that is not `name`
    layouts: tuple = ()                 # its records, for a game that compares them with the structs in its headers
    container = False                   # the files beside the document are files of their own, in formats of their own
    media = False                       # they are pictures, sounds or text to edit, and nothing is left undecoded

    def doc_page(self) -> str:
        return self.page or self.name

    def decode(self, data: bytes) -> tuple[dict, dict[str, bytes]]:
        raise NotImplementedError

    def decode_as(self, data: bytes, name: str) -> tuple[dict, dict[str, bytes]]:
        """`decode`, for a format that names the files beside the document after the file itself."""
        return self.decode(data)

    def encode(self, doc: dict, files: Mapping[str, bytes]) -> bytes:
        raise NotImplementedError


def items_of(doc: dict, key: str) -> list:
    value = doc.get(key)
    if not isinstance(value, list):
        raise DataError(f"`{key}:` is missing or not a list")
    return value


def rows_of(doc: dict, key: str) -> Iterator[tuple[str, dict]]:
    """The rows of a list, each after its place for an error: `waves[3]`."""
    for index, row in enumerate(items_of(doc, key)):
        if not isinstance(row, dict):
            raise DataError(f"{key}[{index}]: this has to be a row, {{key: value, ...}}, not {row!r}")
        yield f"{key}[{index}]", row


def file_of(files: Mapping[str, bytes], name: object, where: str) -> bytes:
    contents = files.get(name) if isinstance(name, str) else None
    if contents is None:
        raise DataError(f"{where}: there is no file {name!r}")
    return contents


# A color of the DS has 5 bits each for red (the lowest), green and blue. Bit 15 is not part of it.

def channels(color: int) -> tuple[int, int, int]:
    """Red, green and blue from 0 to 255."""
    return tuple(value << 3 | value >> 2 for value in (color & 31, color >> 5 & 31, color >> 10 & 31))


def from_channels(red: int, green: int, blue: int) -> int:
    return red >> 3 | green >> 3 << 5 | blue >> 3 << 10


def color_text(color: int) -> str | int:
    """`#rrggbb`, or the number itself if bit 15 is set."""
    return color if color >> 15 else "#" + bytes(channels(color)).hex()


def color_value(value: object, where: str) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 0xFFFF:
        return value
    if isinstance(value, str) and re.fullmatch("#[0-9A-Fa-f]{6}", value):
        return from_channels(*bytes.fromhex(value[1:]))
    raise DataError(f"{where}: a color is #rrggbb, or the DS's number for it, not {value!r}")


def colors(data: bytes) -> list[Note]:
    """All colors in `data`, each with its index as a comment."""
    return [Note(color_text(color), str(index)) for index, (color,) in enumerate(struct.iter_unpack("<H", data))]


def color_bytes(values: object, where: str) -> bytes:
    if not isinstance(values, list):
        raise DataError(f"{where}: this has to be a list of colors")
    return b"".join(color_value(value, f"{where}[{index}]").to_bytes(2, "little")
                    for index, value in enumerate(values))
