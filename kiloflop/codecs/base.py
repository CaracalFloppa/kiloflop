"""What every codec shares: the error a file that does not fit its format raises, the codec interface, the
document helpers, the payload names a container may write as files, and the DS's BGR555 colours as text."""

from __future__ import annotations

import re
import struct

from .yamlout import Note


class DataError(ValueError):
    """A value the binary form cannot hold, or a decoded file that does not fit its format."""


SAFE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*")
SAFE_PATH = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9_.\-]*/)*[A-Za-z0-9_][A-Za-z0-9_.\-]*")


class Codec:
    """One file format: `name` is the `format:` line of a decoded file, `page` its docs/formats page (the name,
    unless formats share a page)."""

    name = ""
    page = ""
    title = ""
    layouts: tuple = ()  # the record layouts it reads (a game's header check compares them with its structs)
    container = False  # True: the payloads stay bytes (files of their own); False: decoded field by field
    media = False  # True: the payloads are the editable form (pictures, sounds, text), not bytes left undecoded

    def doc_page(self) -> str:
        return self.page or self.name

    def decode(self, data: bytes) -> tuple[dict, dict[str, bytes]]:
        raise NotImplementedError

    def decode_as(self, data: bytes, name: str) -> tuple[dict, dict[str, bytes]]:
        """decode, for a payload called `name` in its container (a format may name its own payloads after it)."""
        return self.decode(data)

    def encode(self, doc: dict, files: dict[str, bytes]) -> bytes:
        raise NotImplementedError


def items_of(doc: dict, key: str) -> list:
    value = doc.get(key)
    if not isinstance(value, list):
        raise DataError(f"`{key}:` is missing or not a list")
    return value


def colour_text(c: int) -> str | int:
    """A BGR555 colour as #rrggbb (each 5-bit channel scaled to 8 bits, which reads back exactly); a value with
    bit 15 set stays a number."""
    if c >> 15:
        return c
    r, g, b = c & 31, c >> 5 & 31, c >> 10 & 31
    return "#" + "".join(f"{v << 3 | v >> 2:02x}" for v in (r, g, b))


def colour_value(v, where: str) -> int:
    if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 0xFFFF:
        return v
    if isinstance(v, str) and len(v) == 7 and v[0] == "#":
        try:
            r, g, b = (int(v[i:i + 2], 16) >> 3 for i in (1, 3, 5))
        except ValueError:
            pass
        else:
            return r | g << 5 | b << 10
    raise DataError(f"{where}: a colour is #rrggbb (or a BGR555 number), not {v!r}")


def colours(data: bytes) -> list:
    """The colours of `data` (BGR555, two bytes each), each with its index as a comment."""
    return [Note(colour_text(c), str(i)) for i, c in enumerate(struct.unpack(f"<{len(data) // 2}H", data))]


def colour_bytes(values, where: str) -> bytes:
    if not isinstance(values, list):
        raise DataError(f"{where}: a list of colours expected")
    return b"".join(struct.pack("<H", colour_value(v, f"{where}[{i}]")) for i, v in enumerate(values))
