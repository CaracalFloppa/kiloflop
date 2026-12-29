"""Codecs: each turns a file of the game into a document, which is written as YAML, and back into the same bytes.

They are for formats that every DS game may have. A game's own formats build on them, in its own repository, and the
`data` check (checks/data.py) proves them all on every file of the ROM. Read base.py first, and then one of the formats.

    base.py      what a codec is, and the DS's colors
    record.py    values side by side in a file, described once for reading and writing
    yamlout.py   the YAML that a document is written as

    nitro.py     the frame around Nintendo's resource files
    g3d.py       the textures and name dictionaries in 3D files
    sound/       the sound archive, and the sounds and music in it
    lz.py, huffman.py    the compressions that the DS itself or NitroSDK can undo

    png.py, wav.py       the files that pictures and sounds are edited as
"""
