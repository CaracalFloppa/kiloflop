"""Huffman compression in the DS BIOS's form (GBATEK "BIOS Decompression Functions", HuffUnComp).

    0x00  u32 header       bits 0-3 the data unit's size in bits (4 or 8), 4-7 the type (2), 8-31 the size
                           decompressed
    0x04  u8 tree_size     the tree table's size / 2 - 1 (the table with this byte is (tree_size + 1) * 2 bytes)
    0x05  the tree         a node byte: bits 0-5 the offset to its children, bit 6 the right child (1) is a data
                           unit, bit 7 the left child (0) is; the children of the node at address A are at
                           (A & ~1) + offset * 2 + 2 (left) and the byte after it (right); the root is at 0x05
          the bit stream   32-bit little-endian words read from their top bit: 0 the left child, 1 the right, down
                           to a data unit; 4-bit units fill a byte low nibble first

A compressed glyph is rebuilt from its unit size, its tree (kept as it was) and the data: each unit is written
with the code the tree gives it (the shortest, the 0 branch first when the tree holds a unit twice). Data with a
unit the tree has no code for is compressed with a new tree."""

from __future__ import annotations

import heapq
import struct

from .base import DataError

TYPE = 2


def tree_codes(tree: bytes) -> dict[int, str]:
    """The code of each data unit of `tree` (the bytes from the tree_size byte on): the shortest, 0 before 1."""
    codes: dict[int, str] = {}
    todo = [(1, "")]  # breadth first: shorter codes first, the 0 branch before the 1
    while todo:
        nxt = []
        for at, code in todo:
            if at >= len(tree):
                raise DataError(f"huffman: a tree node at {at} lies outside the tree")
            node = tree[at]
            child = (at + 4 & ~1) - 4 + (node & 0x3F) * 2 + 2  # addresses from 0x04 (the tree_size byte)
            for bit, leaf in ((0, node >> 7 & 1), (1, node >> 6 & 1)):
                if leaf:
                    if child + bit >= len(tree):
                        raise DataError("huffman: a data unit outside the tree")
                    codes.setdefault(tree[child + bit], code + str(bit))
                else:
                    nxt.append((child + bit, code + str(bit)))
        todo = nxt
    return codes


def decompress(data: bytes) -> tuple[bytes, int, bytes, int]:
    """(the data, the unit size, the tree's bytes (from tree_size on), the stream's size in bytes)."""
    if len(data) < 5:
        raise DataError("huffman: too short")
    header = struct.unpack_from("<I", data, 0)[0]
    bits, kind, size = header & 0xF, header >> 4 & 0xF, header >> 8
    if kind != TYPE or bits not in (4, 8):
        raise DataError(f"huffman: header {header:#x} is not 4- or 8-bit Huffman")
    tree_len = (data[4] + 1) * 2
    tree = data[4:4 + tree_len]
    at = 4 + tree_len
    units, want = [], size * 8 // bits
    node = 1
    while len(units) < want:
        if at + 4 > len(data):
            raise DataError("huffman: the stream runs past the end")
        word = struct.unpack_from("<I", data, at)[0]
        at += 4
        for b in range(31, -1, -1):
            bit = word >> b & 1
            n = tree[node]
            child = (node + 4 & ~1) - 4 + (n & 0x3F) * 2 + 2 + bit
            if n >> (7 - bit) & 1:
                units.append(tree[child])
                node = 1
                if len(units) == want:
                    break
            else:
                node = child
    if bits == 8:
        out = bytes(units)
    else:
        out = bytes(units[i] | units[i + 1] << 4 for i in range(0, len(units), 2))
    return out, bits, tree, at - 4 - tree_len


def compress(data: bytes, bits: int, tree: bytes | None) -> bytes:
    """`data` compressed with `tree` (its bytes from tree_size on), or with a new tree when it has no code for a
    unit (or `tree` is None)."""
    units = list(data) if bits == 8 else [v for b in data for v in (b & 0xF, b >> 4)]
    codes = tree_codes(tree) if tree is not None else {}
    if tree is None or any(u not in codes for u in units):
        tree = build_tree(units)
        codes = tree_codes(tree)
    stream = "".join(codes[u] for u in units)
    stream += "0" * (-len(stream) % 32)
    words = b"".join(struct.pack("<I", int(stream[i:i + 32], 2)) for i in range(0, len(stream), 32))
    return struct.pack("<I", bits | TYPE << 4 | len(data) << 8) + tree + words


def build_tree(units: list[int]) -> bytes:
    """A tree for `units` (the tree_size byte on), nodes laid out breadth first: a node's two children side by
    side, after the nodes before them."""
    counts: dict[int, int] = {}
    for u in units:
        counts[u] = counts.get(u, 0) + 1
    if len(counts) == 1:
        (u,) = counts
        counts[u ^ 1] = 0  # a tree needs two leaves
    heap = [(n, i, u) for i, (u, n) in enumerate(sorted(counts.items()))]
    heapq.heapify(heap)
    serial = len(heap)
    while len(heap) > 1:
        a, b = heapq.heappop(heap), heapq.heappop(heap)
        heapq.heappush(heap, (a[0] + b[0], serial, (a[2], b[2])))
        serial += 1
    root = heap[0][2]
    table = bytearray([0, 0])  # [tree_size, root]
    queue = [(1, root)]  # (the node's address in the table, its subtree)
    while queue:
        at, node = queue.pop(0)
        child = len(table) + (len(table) & 1)  # children start at an even address (from 0x04)
        table.extend(bytes(child + 2 - len(table)))
        offset = (child - ((at + 4 & ~1) - 4) - 2) // 2
        if not 0 <= offset < 64:
            raise DataError("huffman: a tree too deep for 6-bit offsets")
        flags = 0
        for bit, sub in enumerate(node):
            if isinstance(sub, tuple):
                queue.append((child + bit, sub))
            else:
                table[child + bit] = sub
                flags |= 0x80 >> bit
        table[at] = offset | flags
    table.extend(bytes(-len(table) % 4))
    table[0] = len(table) // 2 - 1
    return bytes(table)
