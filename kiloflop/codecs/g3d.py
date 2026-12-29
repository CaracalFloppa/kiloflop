"""The textures and the name dictionaries in the DS's 3D files (NSBMD, NSBTX).

A dictionary gives each entry of a block, such as a texture, its name:

    0x00  u8 0, u8 number of entries, u16 size of the dictionary, u16 0 (some older files have 8), u16 where the
          entries' header is
    0x08  a search tree         number of entries + 1 nodes of 4 bytes: see `tree_nodes`
          entries' header       u16 size of an entry, u16 where the names are, counted from this header
          the entries, then a name of 16 bytes for each

The texture block, TEX0. All places count from its start, with the 8 bytes of the block's own header:

    0x08  texels                u32 0, u16 size / 8, u16 0x3C: where the dictionary is, u32 0, u32 where they are
    0x18  4x4 blocks            the same for textures in a compressed format, which Kiloflop doesn't read, and a second
                                u32 where they are
    0x2C  colors                u32 0, u16 size / 8, u16 0, u16 where the dictionary is, u16 0, u32 where they are
    0x3C  dictionary of the textures: u32 what the graphics chip has to know (`TEXTURE_BITS`), u32 the size in pixels
          dictionary of the palettes: u16 where its colors are / 8, u16 0
          texels, colors

Each texture becomes a PNG picture and each palette a list of colors. Which palette a texture is drawn with is up to the
model, so the picture has greys in the place of its colors.

Several names can stand for the same texels or colors. Then the first of them has the picture or the colors, and each of
the others has `same_as` with the name of the first. A texture has flags of its own even then.
"""
from __future__ import annotations

import struct

from . import png
from .base import SAFE_PATH, Codec, DataError, channels, color_bytes, colors, file_of, from_channels, rows_of
from .record import bytes_at

NAME_SIZE = 16
TREE_AT = 8                             # in a dictionary
HEADER = struct.Struct("<4xHH4xI" "4xHH4xII" "4xHxxHxxI")
FIRST_DICTIONARY = 0x3C


# ------------------------------------------------------------------------------------------------------- dictionaries

def read_dict(block: bytes, at: int, where: str) -> tuple[list[bytes], list[str], int, int]:
    """The dictionary at `at`: its entries, their names, a u16 that the DS doesn't use, and where it ends."""
    _, count, size, reserved, header_at = struct.unpack("<BBHHH", bytes_at(block, at, TREE_AT))
    entry_size, names_at = struct.unpack("<HH", bytes_at(block, at + header_at, 4))
    start = at + header_at + 4
    entries = [block[start + entry_size * index:][:entry_size] for index in range(count)]
    names = [name_text(block[at + header_at + names_at + NAME_SIZE * index:][:NAME_SIZE], where)
             for index in range(count)]
    if build_dict(names, entries, entry_size, where, reserved) != block[at:at + size]:
        raise DataError(f"{where}: this dictionary is not laid out like Nintendo's")
    return entries, names, reserved, at + size


def build_dict(names: list[str], entries: list[bytes], entry_size: int, where: str, reserved: int = 0) -> bytes:
    keys = [name_bytes(name, f"{where}: names[{index}]") for index, name in enumerate(names)]
    if len(set(keys)) != len(keys):
        raise DataError(f"{where}: two of them have the same name")
    if len(keys) > 255 or any(len(entry) != entry_size for entry in entries):
        raise DataError(f"{where}: there can be 255 at most, each of {entry_size} bytes")
    tree = b"".join(bytes(node) for node in tree_nodes(keys))
    header_at = TREE_AT + len(tree)
    contents = struct.pack("<HH", entry_size, 4 + entry_size * len(entries)) + b"".join(entries) + b"".join(keys)
    return struct.pack("<BBHHH", 0, len(keys), header_at + len(contents), reserved, header_at) + tree + contents


def tree_nodes(keys: list[bytes]) -> list[tuple[int, int, int, int]]:
    """The tree that the DS finds a name with. A node is (bit, left, right, entry).

    A name is one long number here, its first byte the lowest. The search starts at the node to the left of node 0.
    Each node tells it to look at one bit of the name, and to go left if that is 0 and right if it is 1. The bits get
    lower on the way down. A step can also lead back up, to a node with a higher bit or to the same node. Then the
    search is over: if the name is in the dictionary at all, it is the one of that node's entry.

    So the names below a node agree in all bits above its own, and it is there because they differ in this one. Its
    entry is the first in the dictionary that differs there from the earliest of them. Node 0 stands for a name of
    zeros, which counts as earlier than all others, and looks at the highest bit there is, 127."""
    names = [0, *(int.from_bytes(key, "little") for key in keys)]       # entry 0 is names[1]
    nodes, node_of = [()], {0: 0}                       # node_of: a name's place in `names` -> the node of its entry

    def add(branch: list[int]) -> int:
        """Make the nodes for the names in `branch`, the earliest first. Returns the node to start at."""
        if len(branch) == 1:
            return node_of[branch[0]]
        earliest = names[branch[0]]
        bit = max((names[place] ^ earliest).bit_length() for place in branch) - 1
        sides = [[place for place in branch if names[place] >> bit & 1 == side] for side in (0, 1)]
        first_to_differ = sides[1 - (earliest >> bit & 1)][0]
        node = node_of[first_to_differ] = len(nodes)    # known before its sides are made: one of them can lead to it
        nodes.append(())                                # it comes before the nodes below it
        nodes[node] = (bit, add(sides[0]), add(sides[1]), first_to_differ - 1)
        return node

    nodes[0] = (127, add(list(range(len(names)))), 0, 0)
    return nodes


def name_text(raw: bytes, where: str) -> str:
    text = raw.rstrip(b"\0")
    if b"\0" in text or not text.isascii():
        raise DataError(f"{where}: {raw!r} is not a name")
    return text.decode("ascii")


def name_bytes(name: object, where: str) -> bytes:
    raw = str(name).encode("ascii", "replace")
    if not 0 < len(raw) <= NAME_SIZE or b"\0" in raw:
        raise DataError(f"{where}: a name has 1 to {NAME_SIZE} letters, all of them ASCII, not {name!r}")
    return raw.ljust(NAME_SIZE, b"\0")


# ----------------------------------------------------------------------------------------------------------- textures

# What the graphics chip has to know of a texture (TEXIMAGE_PARAM): the lowest bit of each value, and how many bits.
TEXTURE_BITS = {"place": (0, 16), "repeat_s": (16, 1), "repeat_t": (17, 1), "flip_s": (18, 1), "flip_t": (19, 1),
                "width": (20, 3), "height": (23, 3), "format": (26, 3), "color0_transparent": (29, 1)}
FLAGS = [name for name, (_, count) in TEXTURE_BITS.items() if count == 1]
# The formats by their number: the name, and the bits of a texel. A texel of a3i5 and a5i3 has a color's index in its
# low bits and how solid it is in the others. One of `direct` is a color itself, and solid if bit 15 is set.
FORMATS = {1: ("a3i5", 8), 2: ("palette4", 2), 3: ("palette16", 4), 4: ("palette256", 8), 6: ("a5i3", 8),
           7: ("direct", 16)}
FORMAT_NUMBERS = {name: number for number, (name, _) in FORMATS.items()}
SIDES = [8 << number for number in range(8)]


class TextureBlock(Codec):
    name = "nitro_tex"
    page = "nitro_3d"
    media = True
    title = "Textures: each a picture, the palettes' colors"

    def decode(self, data):
        block = bytes(8) + data                         # places count from the block's header
        _, _, texels_at, _, _, _, _, colors_size, _, colors_at = HEADER.unpack(bytes_at(data, 0, HEADER.size))
        textures, names, reserved, end = read_dict(block, FIRST_DICTIONARY, "textures")
        palettes, palette_names, palette_reserved, _ = read_dict(block, end, "palettes")
        doc, files = {"format": self.name}, {}
        if reserved or palette_reserved:
            doc["reserved"] = [reserved, palette_reserved]
        doc |= {"textures": [], "palettes": []}

        at, first = 0, {}                               # first: where texels are -> the first texture that has them
        for index, (entry, name) in enumerate(zip(textures, names, strict=True)):
            bits, size = struct.unpack("<II", entry)
            values = {key: bits >> low & (1 << count) - 1 for key, (low, count) in TEXTURE_BITS.items()}
            flags = {flag: True for flag in FLAGS if values[flag]}
            if values["place"] in first:
                earlier, earlier_name = first[values["place"]]
                if with_flags(entry, {}) != with_flags(earlier, {}):
                    raise DataError(f"{self.name}: the texture {name!r} has the texels of {earlier_name!r}, but not "
                                    "its size and format")
                doc["textures"].append({"name": name, "same_as": earlier_name, **flags})
                continue
            first[values["place"]] = entry, name
            width, height = SIDES[values["width"]], SIDES[values["height"]]
            if values["format"] not in FORMATS or values["place"] * 8 != at or bits >> 30 or \
                    size != size_in_pixels(width, height):
                raise DataError(f"{self.name}: Kiloflop can't read the texture {name!r}")
            kind, depth = FORMATS[values["format"]]
            texels = block[texels_at + at:][:width * height * depth // 8]
            at += len(texels)
            file = f"{name}.png"
            if not SAFE_PATH.fullmatch(name) or file in files:
                file = f"{index:03d}.png"
            files[file] = picture(texels, width, height, kind, depth, bool(values["color0_transparent"]))
            doc["textures"].append({"name": name, "picture": file, "format": kind, **flags})

        starts = [struct.unpack("<HH", entry)[0] for entry in palettes]
        first = {}                                      # where colors are -> the first palette that has them
        for name, start in zip(palette_names, starts, strict=True):
            first.setdefault(start, name)
        places = [*first, colors_size]
        if places != sorted(places):
            raise DataError(f"{self.name}: the palettes are not in order")
        ends = dict(zip(places, places[1:], strict=False))
        for name, start in zip(palette_names, starts, strict=True):
            part = block[colors_at + 8 * start:colors_at + 8 * ends[start]]
            doc["palettes"].append({"name": name, "colors": colors(part)} if first[start] == name else
                                   {"name": name, "same_as": first[start]})
        return doc, files

    def encode(self, doc, files):
        textures, names, texels = [], [], bytearray()
        for where, row in rows_of(doc, "textures"):
            if "same_as" in row:
                textures.append(with_flags(same_as(row, where, names, textures), row))
                names.append(row.get("name"))
                continue
            kind = row.get("format")
            if kind not in FORMAT_NUMBERS:
                raise DataError(f"{where}.format: this has to be one of {', '.join(FORMAT_NUMBERS)}")
            width, height, contents = texel_bytes(file_of(files, row.get("picture"), f"{where}.picture"), kind,
                                                  FORMATS[FORMAT_NUMBERS[kind]][1], row["picture"])
            values = {"place": in_eights(texels, where), "width": SIDES.index(width), "height": SIDES.index(height),
                      "format": FORMAT_NUMBERS[kind], **{flag: bool(row.get(flag)) for flag in FLAGS}}
            bits = sum(values[key] << low for key, (low, _) in TEXTURE_BITS.items())
            textures.append(struct.pack("<II", bits, size_in_pixels(width, height)))
            names.append(row.get("name"))
            texels += contents
        palettes, palette_names, all_colors = [], [], bytearray()
        for where, row in rows_of(doc, "palettes"):
            if "same_as" in row:
                palettes.append(same_as(row, where, palette_names, palettes))
                palette_names.append(row.get("name"))
                continue
            contents = color_bytes(row.get("colors"), f"{where}.colors")
            if len(contents) % 8:
                raise DataError(f"{where}.colors: the number of colors has to be a multiple of 4")
            palettes.append(struct.pack("<HH", in_eights(all_colors, where), 0))
            palette_names.append(row.get("name"))
            all_colors += contents
        reserved = doc.get("reserved", [0, 0])
        if not (isinstance(reserved, list) and [type(number) for number in reserved] == [int, int]):
            raise DataError("reserved: this has to be two numbers, the textures' and the palettes'")

        texture_dictionary = build_dict(names, textures, 8, "textures", reserved[0] & 0xFFFF)
        palette_dictionary = build_dict(palette_names, palettes, 4, "palettes", reserved[1] & 0xFFFF)
        palettes_at = FIRST_DICTIONARY + len(texture_dictionary)
        texels_at = palettes_at + len(palette_dictionary)
        colors_at = texels_at + len(texels)
        return HEADER.pack(in_eights(texels, "textures"), FIRST_DICTIONARY, texels_at,
                           0, FIRST_DICTIONARY, colors_at, colors_at,
                           in_eights(all_colors, "palettes"), palettes_at, colors_at) + \
            texture_dictionary + palette_dictionary + texels + all_colors


def same_as(row: dict, where: str, names: list, entries: list[bytes]) -> bytes:
    """The entry of the earlier row whose texels or colors this row has, too."""
    if row["same_as"] not in names:
        raise DataError(f"{where}.same_as: no row before this one is called {row['same_as']!r}")
    return entries[names.index(row["same_as"])]


def with_flags(entry: bytes, row: dict) -> bytes:
    """A texture's entry with the flags that `row` has."""
    bits, size = struct.unpack("<II", entry)
    for flag in FLAGS:
        bit = 1 << TEXTURE_BITS[flag][0]
        bits = bits | bit if row.get(flag) else bits & ~bit
    return struct.pack("<II", bits, size)


def size_in_pixels(width: int, height: int) -> int:
    return width | height << 11 | 1 << 31


def in_eights(contents: bytes | bytearray, where: str) -> int:
    if len(contents) // 8 > 0xFFFF:
        raise DataError(f"{where}: all together can't be larger than 512 KB")
    return len(contents) // 8


def picture(texels: bytes, width: int, height: int, kind: str, depth: int, transparent: bool) -> bytes:
    if kind == "direct":
        return png.write_rgba(width, height, b"".join(bytes([*channels(color), 255 * (color >> 15)])
                                                      for (color,) in struct.iter_unpack("<H", texels)))
    # The first texel is in a byte's lowest bits.
    pixels = bytes(byte >> low & (1 << depth) - 1 for byte in texels for low in range(0, 8, depth))
    return png.write(width, height, pixels, depth, png.grey_ramp(1 << depth), transparent=0 if transparent else None)


def texel_bytes(data: bytes, kind: str, depth: int, where: str) -> tuple[int, int, bytes]:
    """A picture's width, height and texels."""
    if kind == "direct":
        width, height, pixels = png.read_rgba(data, where)
        texels = b"".join(struct.pack("<H", from_channels(red, green, blue) | (alpha >= 128) << 15)
                          for red, green, blue, alpha in struct.iter_unpack("4B", pixels))
    else:
        width, height, pixels, _ = png.read(data, where)
        if any(pixel >> depth for pixel in pixels):
            raise DataError(f"{where}: this format has only {1 << depth} colors")
        in_a_byte = 8 // depth
        texels = bytes(sum(pixel << depth * place for place, pixel in enumerate(pixels[at:at + in_a_byte]))
                       for at in range(0, len(pixels), in_a_byte))
    if width not in SIDES or height not in SIDES:
        raise DataError(f"{where}: this is {width}x{height}. Each side of a texture has to be one of "
                        f"{', '.join(map(str, SIDES))}")
    return width, height, texels
