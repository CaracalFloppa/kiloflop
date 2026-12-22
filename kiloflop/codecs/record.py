r"""Records: values that stand side by side in a file, and are one row of the YAML.

A record is a tuple of fields in the order of the file. Reading and writing both go by it, so the two can't disagree:

    WAVE = (Choice("format", {0: "pcm8", 1: "pcm16"}), Flag("loop"), Number("rate", 2))

    read_record(WAVE, b"\x01\x00\x40\x1f")                                       gives the row
    write_record(WAVE, {"format": "pcm16", "loop": False, "rate": 8000}, "...")  gives the bytes

A field knows its size, reads its bytes as one or more keys of the row, and writes them again from the row. All numbers
in the DS's files are little-endian. `where` is the row's place in the document, for errors.
"""
from __future__ import annotations

import struct
from collections.abc import Sequence
from dataclasses import dataclass

from .base import DataError


@dataclass(frozen=True)
class Number:
    name: str
    size: int = 1

    def read(self, raw: bytes) -> dict:
        return {self.name: int.from_bytes(raw, "little")}

    def write(self, row: dict, where: str) -> bytes:
        return number_bytes(row.get(self.name), self.size, f"{where}.{self.name}")


@dataclass(frozen=True)
class Numbers:
    """A list of numbers. If `none` is given, a number of that value is `null` in the row."""
    name: str
    count: int
    each: int = 1                       # the size of one
    none: int | None = None

    @property
    def size(self) -> int:
        return self.count * self.each

    def read(self, raw: bytes) -> dict:
        numbers = [int.from_bytes(raw[at:at + self.each], "little") for at in range(0, self.size, self.each)]
        return {self.name: [None if number == self.none else number for number in numbers]}

    def write(self, row: dict, where: str) -> bytes:
        numbers = row.get(self.name)
        if not isinstance(numbers, list) or len(numbers) != self.count:
            raise DataError(f"{where}.{self.name}: this has to be a list of {self.count} numbers")
        return b"".join(number_bytes(self.none if number is None else number, self.each, f"{where}.{self.name}")
                        for number in numbers)


@dataclass(frozen=True)
class Choice:
    """A number of one byte that stands for one of a few names."""
    name: str
    names: dict[int, str]
    size = 1

    def read(self, raw: bytes) -> dict:
        if raw[0] not in self.names:
            raise DataError(f"there is no {self.name} {raw[0]}")
        return {self.name: self.names[raw[0]]}

    def write(self, row: dict, where: str) -> bytes:
        for number, name in self.names.items():
            if name == row.get(self.name):
                return bytes([number])
        raise DataError(f"{where}.{self.name}: this has to be one of {', '.join(self.names.values())}")


@dataclass(frozen=True)
class Flag:
    """A byte whose lowest bit means yes. If others are set too, `flags` has the whole byte."""
    name: str
    size = 1

    def read(self, raw: bytes) -> dict:
        return {self.name: bool(raw[0] & 1), **({"flags": raw[0]} if raw[0] > 1 else {})}

    def write(self, row: dict, where: str) -> bytes:
        return number_bytes(row["flags"], 1, f"{where}.flags") if "flags" in row else bytes([bool(row.get(self.name))])


@dataclass(frozen=True)
class Bits:
    """A number whose bits each stand for a name, the lowest for the first. The row lists those that are set."""
    name: str
    names: Sequence
    size: int = 1

    def read(self, raw: bytes) -> dict:
        number = int.from_bytes(raw, "little")
        if number >> len(self.names):
            raise DataError(f"{self.name} has bits that nothing is known about: {number:#x}")
        return {self.name: [name for bit, name in enumerate(self.names) if number >> bit & 1]}

    def write(self, row: dict, where: str) -> bytes:
        listed = row.get(self.name)
        if not isinstance(listed, list) or any(name not in self.names for name in listed):
            raise DataError(f"{where}.{self.name}: this has to be a list of any of {', '.join(map(str, self.names))}")
        return sum(1 << bit for bit, name in enumerate(self.names) if name in listed).to_bytes(self.size, "little")


@dataclass(frozen=True)
class Reserved:
    """Bytes without a meaning, which are nearly always 0. The row has them only if they are not."""
    size: int

    def read(self, raw: bytes) -> dict:
        return {"reserved": raw.hex()} if any(raw) else {}

    def write(self, row: dict, where: str) -> bytes:
        raw = hex_bytes(row.get("reserved", ""), f"{where}.reserved")
        if len(raw) > self.size:
            raise DataError(f"{where}.reserved: this has to be {self.size} bytes")
        return raw.ljust(self.size, b"\0")


def number_bytes(value: object, size: int, where: str) -> bytes:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 256 ** size:
        raise DataError(f"{where}: this has to be a number from 0 to {256 ** size - 1}, not {value!r}")
    return value.to_bytes(size, "little")


def hex_bytes(text: object, where: str) -> bytes:
    try:
        return bytes.fromhex(str(text))
    except ValueError:
        raise DataError(f"{where}: this has to be bytes as pairs of hexadecimal digits, not {text!r}") from None


def read_record(record: tuple, data: bytes, at: int = 0) -> dict:
    row = {}
    for field in record:
        row |= field.read(bytes_at(data, at, field.size))
        at += field.size
    return row


def write_record(record: tuple, row: dict, where: str) -> bytes:
    return b"".join(field.write(row, where) for field in record)


def record_size(record: tuple) -> int:
    return sum(field.size for field in record)


def bytes_at(data: bytes, at: int, size: int) -> bytes:
    if at + size > len(data):
        raise DataError(f"the file ends before {at + size:#x}, where a part of it should")
    return data[at:at + size]


def u32s(data: bytes, at: int, count: int) -> tuple[int, ...]:
    return struct.unpack(f"<{count}I", bytes_at(data, at, 4 * count))


def u32(data: bytes, at: int) -> int:
    return u32s(data, at, 1)[0]


def align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment
