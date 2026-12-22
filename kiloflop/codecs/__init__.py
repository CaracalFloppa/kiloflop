"""Codecs for the DS's file formats, shared by every game's data tools: each turns a file's bytes into a document
(plain data, written as YAML) and back, byte for byte. A game's own formats build on them, in its own
repository, and the `data` check (checks/data.py) runs them all.

    base.py      the codec interface (Codec), DataError, the document helpers, BGR555 colours as text
    yamlout.py   the YAML writer: a table row on one line, comments for indexes and ids
    nitro.py     the NITRO resource file container (NCLR, NCBR, NCER, NANR, NSBMD, ...)
    lz.py        LZ77 compression, as the BIOS / NitroSDK decompress it
    huffman.py   Huffman compression in the DS BIOS's form
    g3d.py       the 3D NITRO files' name dictionaries and textures
    sound.py     the sound archive (SDAT) and its wave archives, streams, instrument banks, sequences and sequence
                 archives
    wav.py       WAV sound files (the standard library only)
    png.py       indexed and RGBA PNG pictures (the standard library only)
"""
