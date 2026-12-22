"""The 3D NITRO files' blocks (NitroSystem nnsys/g3d/binres/res_struct.h):
the name dictionaries they all use, and the texture block (TEX0) of the NSBTX and NSBMD files.

A dictionary (NNSG3dResDict) names a block's resources: u8 revision (0), u8 count, u16 the dictionary's size,
u16 dummy_ (0, but 8 in a few older files: `reserved`), u16 where the entries start; count + 1 tree nodes {u8 bit, u8
left, u8 right, u8 entry}; the entries' header {u16 an entry's size, u16 where the names start} and their data; a
16-byte name each (zero-padded). The nodes are a PATRICIA tree over the names' bits (bit b: bit b % 8 of byte b // 8),
which NNS_G3dGetResDictIdxByName walks: the converter inserts the names in entry order and numbers the nodes in
preorder (a node, its left subtree, its right subtree). The build makes the tree again from the names, so only the
names and the entries' data are decoded.

Texture block (NNSG3dResTex, offsets from the block's start, its 8-byte header included):
    0x08  texInfo      u32 VRAM key (0), u16 the texels' size / 8, u16 the dictionary (0x3C), u16 flag, u16 0,
                       u32 where the texels start
    0x18  tex4x4Info   the same and u32 where the 4x4 blocks' palette indexes start
    0x2C  plttInfo     u32 VRAM key (0), u16 the colours' size / 8, u16 flag, u16 the palette dictionary, u16 0,
                       u32 where the colours start
    0x3C  the texture dictionary (an entry: u32 TEXIMAGE_PARAM, u32 the size before the converter rounded it up),
          the palette dictionary (an entry: u16 the palette's offset / 8, u16 flag), the texels, the colours

Each texture decodes to a picture (`<name>.png`): an indexed PNG of its texels for the palette formats (palette4,
palette16, palette256: the palette index; a3i5 / a5i3: the texel byte, the index in its low 5 / 3 bits, alpha in
the rest), an RGBA PNG for direct colour. Its TEXIMAGE_PARAM bits are YAML; the palettes are colour lines. The
model's materials pair textures with palettes (MDL0), so a picture's palette is greys."""

from __future__ import annotations

import struct

from . import png
from .base import SAFE_PATH, Codec, DataError, colour_bytes, colours, items_of

NAME_SIZE = 16


def name_text(raw: bytes, where: str) -> str:
    text = raw.split(b"\0", 1)[0]
    if raw[len(text):].strip(b"\0"):
        raise DataError(f"{where}: bytes after a name's end")
    try:
        return text.decode("ascii")
    except UnicodeDecodeError as e:
        raise DataError(f"{where}: a name that is not ASCII") from e


def name_bytes(name, where: str) -> bytes:
    raw = str(name).encode("ascii", "replace")
    if len(raw) > NAME_SIZE or b"\0" in raw:
        raise DataError(f"{where}: a name is at most {NAME_SIZE} ASCII characters")
    return raw.ljust(NAME_SIZE, b"\0")


def read_dict(block: bytes, at: int, where: str) -> tuple[list[bytes], list[str], int, int]:
    """(each entry's data, the names, its dummy_ field, where the dictionary ends) of the dictionary at `at`,
    checked to be the one build_dict makes."""
    if at + 8 > len(block):
        raise DataError(f"{where}: no dictionary at {at:#x}")
    count = block[at + 1]
    size, reserved = struct.unpack_from("<HH", block, at + 2)
    unit, ofs_name = struct.unpack_from("<HH", block, at + 8 + 4 * (count + 1))
    start = at + 8 + 4 * (count + 1) + 4
    data = [block[start + unit * i:start + unit * (i + 1)] for i in range(count)]
    names_at = at + 8 + 4 * (count + 1) + ofs_name
    names = [name_text(block[names_at + NAME_SIZE * i:names_at + NAME_SIZE * (i + 1)], where) for i in range(count)]
    again = build_dict(names, data, unit, where, reserved)
    if block[at:at + size] != again:
        raise DataError(f"{where}: a dictionary Kiloflop does not lay out")
    return data, names, reserved, at + size


def build_dict(names: list[str], data: list[bytes], unit: int, where: str, reserved: int = 0) -> bytes:
    keys = [name_bytes(n, f"{where}: names[{i}]") for i, n in enumerate(names)]
    if len(set(keys)) != len(keys):
        raise DataError(f"{where}: two resources share a name")
    if len(keys) > 255 or any(len(d) != unit for d in data):
        raise DataError(f"{where}: at most 255 entries, each {unit} bytes")
    nodes = tree_nodes(keys)
    head = 8 + 4 * len(nodes)
    body = b"".join(struct.pack("<BBBB", *n) for n in nodes)
    entries = struct.pack("<HH", unit, 4 + unit * len(data)) + b"".join(data) + b"".join(keys)
    return struct.pack("<BBHHH", 0, len(keys), head + len(entries), reserved, head) + body + entries


def bit(key: bytes, b: int) -> int:
    return key[b >> 3] >> (b & 7) & 1


def tree_nodes(keys: list[bytes]) -> list[tuple[int, int, int, int]]:
    """The dictionary's tree nodes (bit, left, right, entry) for `keys` (see the module's doc)."""
    nodes = [[127, 0, 0, 0]]  # the head: its left child is the root
    for i, k in enumerate(keys):
        p, x = 0, nodes[0][1]
        while nodes[p][0] > nodes[x][0]:
            p, x = x, nodes[x][1 + bit(k, nodes[x][0])]
        near = keys[nodes[x][3]] if x else bytes(NAME_SIZE)
        b = next(b for b in range(127, -1, -1) if bit(k, b) != bit(near, b))
        p, x = 0, nodes[0][1]
        while nodes[p][0] > nodes[x][0] > b:
            p, x = x, nodes[x][1 + bit(k, nodes[x][0])]
        n = len(nodes)
        node = [b, x, x, i]
        node[1 + bit(k, b)] = n
        nodes.append(node)
        nodes[p][1 + bit(k, nodes[p][0])] = n
    order = [0]

    def visit(i: int, above: int) -> None:
        if nodes[i][0] < above and i not in order:
            order.append(i)
            visit(nodes[i][1], nodes[i][0])
            visit(nodes[i][2], nodes[i][0])

    visit(nodes[0][1], 128)
    order += [i for i in range(len(nodes)) if i not in order]
    number = {old: new for new, old in enumerate(order)}
    return [(nodes[o][0], number[nodes[o][1]], number[nodes[o][2]], nodes[o][3]) for o in order]


# GX_TEXFMT_*: the name a texture's format has here, and its bits a texel.
TEX_FORMATS = {1: ("a3i5", 8), 2: ("palette4", 2), 3: ("palette16", 4), 4: ("palette256", 8), 6: ("a5i3", 8),
               7: ("direct", 16)}
TEX_FORMAT_IDS = {name: k for k, (name, _bits) in TEX_FORMATS.items()}
# TEXIMAGE_PARAM's flag bits: the YAML keys.
TEX_FLAGS = {"repeat_s": 16, "repeat_t": 17, "flip_s": 18, "flip_t": 19, "colour0_transparent": 29}


class TextureBlock(Codec):
    name = "nitro_tex"
    page = "nitro_3d"
    media = True
    title = "Textures: each a picture, the palettes' colours"

    def decode(self, data):
        block = b"TEX0" + struct.pack("<I", len(data) + 8) + data  # the offsets count from the block's start
        if len(block) < 0x3C:
            raise DataError(f"{self.name}: too short")
        tex_at = struct.unpack_from("<I", block, 0x14)[0]
        pltt_size, pltt_at = struct.unpack_from("<4xH6xI", block, 0x2C)
        entries, names, reserved, at = read_dict(block, 0x3C, f"{self.name}: textures")
        pal_entries, pal_names, pal_reserved, _end = read_dict(block, at, f"{self.name}: palettes")
        doc = {"format": self.name}
        if reserved or pal_reserved:
            doc["reserved"] = [reserved, pal_reserved]
        doc |= {"textures": [], "palettes": []}
        files = {}
        offset = 0
        for i, (entry, name) in enumerate(zip(entries, names, strict=True)):
            param, extra = struct.unpack("<II", entry)
            fmt = param >> 26 & 7
            if fmt not in TEX_FORMATS or (param & 0xFFFF) * 8 != offset or param >> 30:
                raise DataError(f"{self.name}: texture {name!r} is not one that Kiloflop lays out")
            kind, bits = TEX_FORMATS[fmt]
            w, h = 8 << (param >> 20 & 7), 8 << (param >> 23 & 7)
            if extra != (w | h << 11 | 1 << 31):
                raise DataError(f"{self.name}: texture {name!r} keeps another size than its own")
            size = w * h * bits // 8
            texels = block[tex_at + offset:tex_at + offset + size]
            offset += size
            file = f"{name}.png" if SAFE_PATH.fullmatch(name) and f"{name}.png" not in files else f"{i:03d}.png"
            files[file] = picture(texels, w, h, kind, bits, bool(param >> 29 & 1))
            row = {"name": name, "picture": file, "format": kind}
            row.update({k: bool(param >> b & 1) for k, b in TEX_FLAGS.items() if param >> b & 1})
            doc["textures"].append(row)
        pal_offsets = [struct.unpack("<HH", e) for e in pal_entries]
        ends = [o for o, _f in pal_offsets[1:]] + [pltt_size]
        for (off, flag), end, name in zip(pal_offsets, ends, pal_names, strict=True):
            if flag or end < off:
                raise DataError(f"{self.name}: palette {name!r} is not one that Kiloflop lays out")
            doc["palettes"].append({"name": name, "colours": colours(block[pltt_at + off * 8:pltt_at + end * 8])})
        return doc, files  # romdata.tree builds it again and compares

    def encode(self, doc, files):
        params, names, texels = [], [], bytearray()
        for i, row in enumerate(items_of(doc, "textures")):
            where = f"textures[{i}]"
            if not isinstance(row, dict) or row.get("format") not in TEX_FORMAT_IDS:
                raise DataError(f"{where}.format: one of {', '.join(TEX_FORMAT_IDS)}")
            kind = row["format"]
            bits = TEX_FORMATS[TEX_FORMAT_IDS[kind]][1]
            name = row.get("picture")
            if name not in files:
                raise DataError(f"{where}.picture: no file {name!r}")
            w, h, raw = texel_bytes(files[name], kind, bits, name)
            param = len(texels) // 8 | (w.bit_length() - 4) << 20 | (h.bit_length() - 4) << 23 | \
                TEX_FORMAT_IDS[kind] << 26
            for k, b in TEX_FLAGS.items():
                param |= bool(row.get(k)) << b
            if len(texels) // 8 > 0xFFFF:
                raise DataError(f"{where}: the texels pass 512 KB")
            params.append(struct.pack("<II", param, w | h << 11 | 1 << 31))
            names.append(row.get("name"))
            texels += raw
        pal_names, pal_entries, cols = [], [], bytearray()
        for i, row in enumerate(items_of(doc, "palettes")):
            where = f"palettes[{i}]"
            if not isinstance(row, dict):
                raise DataError(f"{where}: name and colours")
            raw = colour_bytes(row.get("colours"), f"{where}.colours")
            if len(raw) % 8:
                raise DataError(f"{where}.colours: a multiple of 4 colours")
            pal_names.append(row.get("name"))
            pal_entries.append(struct.pack("<HH", len(cols) // 8, 0))
            cols += raw
        reserved = doc.get("reserved", [0, 0])
        if not (isinstance(reserved, list) and len(reserved) == 2 and all(isinstance(v, int) for v in reserved)):
            raise DataError("reserved: [<the texture dictionary's>, <the palette dictionary's>]")
        tex_dict = build_dict(names, params, 8, "textures", reserved[0] & 0xFFFF)
        pltt_dict = build_dict(pal_names, pal_entries, 4, "palettes", reserved[1] & 0xFFFF)
        pltt_dict_at = 0x3C + len(tex_dict)
        tex_at = pltt_dict_at + len(pltt_dict)
        pltt_at = tex_at + len(texels)
        if len(texels) // 8 > 0xFFFF or len(cols) // 8 > 0xFFFF:
            raise DataError("the texels or the colours pass 512 KB")
        head = struct.pack("<IHHHHI", 0, len(texels) // 8, 0x3C, 0, 0, tex_at) + \
            struct.pack("<IHHHHII", 0, 0, 0x3C, 0, 0, pltt_at, pltt_at) + \
            struct.pack("<IHHHHI", 0, len(cols) // 8, 0, pltt_dict_at, 0, pltt_at)
        return head + tex_dict + pltt_dict + bytes(texels) + bytes(cols)


def picture(texels: bytes, w: int, h: int, kind: str, bits: int, transparent: bool) -> bytes:
    if kind == "direct":
        rgba = bytearray()
        for (v,) in struct.iter_unpack("<H", texels):
            rgba += bytes(c << 3 | c >> 2 for c in (v & 31, v >> 5 & 31, v >> 10 & 31)) + bytes([255 * (v >> 15)])
        return png.write_rgba(w, h, rgba)
    if bits == 8:
        pixels = texels
    else:
        per, mask = 8 // bits, (1 << bits) - 1
        pixels = bytes(b >> (bits * k) & mask for b in texels for k in range(per))  # the first texel lowest
    return png.write(w, h, pixels, bits, png.grey_ramp(1 << bits), transparent=0 if transparent else None)


def texel_bytes(data: bytes, kind: str, bits: int, where: str) -> tuple[int, int, bytes]:
    if kind == "direct":
        w, h, rgba = png.read_rgba(data, where)
        raw = b"".join(struct.pack("<H", rgba[i] >> 3 | rgba[i + 1] >> 3 << 5 | rgba[i + 2] >> 3 << 10 |
                                   (rgba[i + 3] >= 128) << 15) for i in range(0, len(rgba), 4))
    else:
        w, h, pixels, _palette = png.read(data, where)
        if any(v >> bits for v in pixels):
            raise DataError(f"{where}: a texel above {(1 << bits) - 1}")
        if bits == 8:
            raw = bytes(pixels)
        else:
            per = 8 // bits
            raw = bytes(sum(pixels[i + k] << (bits * k) for k in range(per)) for i in range(0, len(pixels), per))
    if w not in (8, 16, 32, 64, 128, 256, 512, 1024) or h not in (8, 16, 32, 64, 128, 256, 512, 1024):
        raise DataError(f"{where}: {w}x{h}; a texture's sides are 8 to 1024, a power of two")
    return w, h, raw
