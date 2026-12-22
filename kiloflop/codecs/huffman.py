"""Huffman compression, as the DS's own code in its ROM undoes it (HuffUnComp).

Each unit of 4 or 8 bits is written as a code of its own length, short for the frequent ones. The codes come from a
tree: each step down reads one bit, 0 for left and 1 for right, until it ends at a unit.

    0x00  u32 header        bits 0-3: a unit's size in bits, 4-7: 2 for Huffman, 8 and up: the size of the data
    0x04  the tree          u8 half the size of the tree, less 1; then its nodes. A node is a byte that says where
                            the two below it are, side by side: bits 0-5 how far ahead, bit 6 if the right one is a
                            unit and no node, bit 7 the same for the left one
          the codes         in words of 32 bits, each from its highest bit down. Of a byte's two units of 4 bits, the
                            lower comes first

Several trees can be as good as each other, so a file keeps the original's. A new one is made only if the data has a
unit that the tree has no code for.
"""
from __future__ import annotations

import heapq
import struct
from collections import Counter

from .base import DataError

TYPE = 2
ROOT = 1                                # where the first node is in the tree
LEFT_IS_UNIT, RIGHT_IS_UNIT = 0x80, 0x40


def below(tree: bytes, node: int) -> list[tuple[int, bool]]:
    """What is to the left and to the right of the node at `node`: where it is, and whether it is a unit."""
    left = (node & ~1) + 2 * (tree[node] & 0x3F) + 2
    if left + 1 >= len(tree):
        raise DataError(f"huffman: the node at {node} leads out of the tree")
    return [(left, bool(tree[node] & LEFT_IS_UNIT)), (left + 1, bool(tree[node] & RIGHT_IS_UNIT))]


def tree_codes(tree: bytes) -> dict[int, str]:
    """The code of each unit, such as "0110". If the tree has a unit twice, the shorter code counts, or the one further
    left."""
    codes = {}
    waiting = [(ROOT, "")]
    for node, code in waiting:                          # which grows on the way, so that shorter codes come first
        if len(code) > len(tree):
            raise DataError("huffman: the tree leads back into itself")
        for bit, (place, is_unit) in enumerate(below(tree, node)):
            if is_unit:
                codes.setdefault(tree[place], f"{code}{bit}")
            else:
                waiting.append((place, f"{code}{bit}"))
    return codes


def decompress(data: bytes) -> tuple[bytes, int, bytes, int]:
    """The data, the size of a unit in bits, the tree, and the size of the codes in bytes."""
    if len(data) < 5 or data[0] not in (TYPE << 4 | 4, TYPE << 4 | 8):
        raise DataError("huffman: this is not compressed with Huffman codes")
    unit_size, size = data[0] & 0xF, int.from_bytes(data[1:4], "little")
    codes_at = 4 + 2 * (data[4] + 1)
    tree = data[4:codes_at]
    units, wanted = [], size * 8 // unit_size
    at, node = codes_at, ROOT
    while len(units) < wanted:
        if at + 4 > len(data):
            raise DataError("huffman: the data ends too early")
        for bit in f"{int.from_bytes(data[at:at + 4], 'little'):032b}":
            node, is_unit = below(tree, node)[int(bit)]
            if is_unit:
                units.append(tree[node])
                node = ROOT
                if len(units) == wanted:
                    break
        at += 4
    return join_units(units, unit_size), unit_size, tree, at - codes_at


def compress(data: bytes, unit_size: int, tree: bytes | None) -> bytes:
    """Compress with this tree, if it has a code for every unit, or else with a new one."""
    units = data if unit_size == 8 else [unit for byte in data for unit in (byte & 0xF, byte >> 4)]
    codes = tree_codes(tree) if tree else {}
    if not tree or any(unit not in codes for unit in units):
        tree = build_tree(units)
        codes = tree_codes(tree)
    bits = "".join(codes[unit] for unit in units)
    bits += "0" * (-len(bits) % 32)
    words = [int(bits[at:at + 32], 2) for at in range(0, len(bits), 32)]
    return struct.pack("<I", unit_size | TYPE << 4 | len(data) << 8) + tree + struct.pack(f"<{len(words)}I", *words)


def join_units(units: list[int], unit_size: int) -> bytes:
    if unit_size == 8:
        return bytes(units)
    return bytes(low | high << 4 for low, high in zip(units[::2], units[1::2], strict=True))


def build_tree(units: bytes | list[int]) -> bytes:
    """The best tree for these units: again and again, the two rarest parts become one."""
    counts = Counter(units)
    for spare in (0, 1):
        if len(counts) < 2:                             # a tree has two sides at least
            counts.setdefault(spare, 0)
    parts = [(count, order, unit) for order, (unit, count) in enumerate(sorted(counts.items()))]
    heapq.heapify(parts)
    for order in range(len(counts), 2 * len(counts) - 1):
        (count, _, left), (other_count, _, right) = heapq.heappop(parts), heapq.heappop(parts)
        heapq.heappush(parts, (count + other_count, order, (left, right)))

    # The nodes are in rows, from the top down. A part is a unit, or the pair of parts that a node leads to.
    tree = bytearray(2)
    waiting = [(ROOT, parts[0][2])]
    for node, pair in waiting:
        left = len(tree)
        distance = (left - (node & ~1) - 2) // 2
        if distance > 0x3F:
            raise DataError("huffman: Kiloflop can't make a tree for so many different units")
        tree[node] = distance
        for place, part, is_unit in zip((left, left + 1), pair, (LEFT_IS_UNIT, RIGHT_IS_UNIT), strict=True):
            tree.append(0)
            if isinstance(part, tuple):
                waiting.append((place, part))
            else:
                tree[place] = part
                tree[node] |= is_unit
    tree += bytes(-len(tree) % 4)
    tree[0] = len(tree) // 2 - 1
    return bytes(tree)
