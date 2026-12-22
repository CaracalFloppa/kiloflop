"""The codecs, on small files made by hand: what a document looks like, that it gives the same bytes again, and that a
mistake in it is explained. The `data` check does the same with every file of a real game."""
from __future__ import annotations

import unittest

import yaml

from kiloflop.codecs import g3d, huffman, lz, png, sound, wav, yamlout
from kiloflop.codecs.base import Codec, DataError


class CodecTest(unittest.TestCase):
    def round_trip(self, codec: Codec, doc: dict, files: dict[str, bytes]) -> bytes:
        """Build a document, and expect it to come back the same from the built file, by way of YAML."""
        doc = {"format": codec.name, **doc}
        built = codec.encode(doc, files)
        decoded, decoded_files = codec.decode(built)
        self.assertEqual(yaml.safe_load(yamlout.dump(decoded)), doc)
        self.assertEqual(codec.encode(doc, decoded_files), built)
        return built

    def test_a_sound_archive_with_all_its_parts(self):
        silence = wav.write("pcm8", 8000, b"\x80" * 4)
        waves = self.round_trip(sound.WaveArchive(), {"version": 0x100, "waves": [
            {"file": "wave_000.wav", "loop": True, "timer": 2094, "loop_start": 0, "loop_length": 1}]},
                                {"wave_000.wav": silence})
        tone = {"wave": 0, "wave_archive": 0, "key": 60, "attack": 127, "decay": 127, "sustain": 127, "release": 127,
                "pan": 64}
        instruments = self.round_trip(sound.InstrumentBank(), {"version": 0x100, "instruments": [
            {"type": "pcm", **tone}, None, {"type": "drum_set", "min": 35, "max": 36, "keys": [
                {"type": "pcm", **tone}, {"type": "noise", **tone}]}, {"same_as": 0}], "data_order": [2, 0]}, {})
        text = b"L_0000:\n    prg 1\n    note 60 127 200\n    if volume random(90,100)\n    jump L_0000\n"
        sequence = self.round_trip(sound.Sequence(), {"version": 0x100, "file": "sequence.txt"},
                                   {"sequence.txt": text})
        archive = self.round_trip(sound.SoundArchive(), {
            "version": 0x100, "symbols": True,
            "sequences": [None, {"name": "HEN", "file": "HEN.sseq", "bank": "FARM", "volume": 100,
                                 "channel_priority": 64, "player_priority": 64, "player": 0}],
            "sequence_archives": [],
            "banks": [{"name": "FARM", "file": "FARM.sbnk", "wave_archives": ["CLUCKS", None, None, None]}],
            "wave_archives": [{"name": "CLUCKS", "file": "CLUCKS.swar", "single_load": False}],
            "players": [{"name": None, "seq_max": 1, "channels": [0, 15], "heap_size": 0x1000}],
            "groups": [{"name": "ALL", "items": [{"type": "sequence", "load": ["sequence", "wave"], "index": "HEN"}]}],
            "stream_players": [{"name": "RADIO", "channels": [4, 5]}], "streams": [],
            "files": ["HEN.sseq", "FARM.sbnk", "CLUCKS.swar"],
        }, {"HEN.sseq": sequence, "FARM.sbnk": instruments, "CLUCKS.swar": waves})
        self.assertEqual(len(archive) % 32, 0)

    def test_textures(self):
        picture = png.write(8, 8, bytes(range(4)) * 16, 2, png.grey_ramp(4))
        self.round_trip(g3d.TextureBlock(), {
            "textures": [{"name": "hen", "picture": "hen.png", "format": "palette4", "repeat_s": True}],
            "palettes": [{"name": "hen_pl", "colors": ["#ffffff", "#000000", "#ff0000", 0x8000]}],
        }, {"hen.png": picture})

    def test_the_tree_of_a_dictionary(self):
        """The DS's own search, which has to find every name."""
        names = [b"hen", b"cow", b"cow_shed", b"egg", b"hen_house", b"e"]
        nodes = g3d.tree_nodes([name.ljust(16, b"\0") for name in names])
        for entry, name in enumerate(names):
            above, node = nodes[0], nodes[nodes[0][1]]
            while node[0] < above[0]:
                above, node = node, nodes[node[1 + (int.from_bytes(name, "little") >> node[0] & 1)]]
            self.assertEqual(node[3], entry)

    def test_compression(self):
        data = b"cluck cluck, cluck cluck cluck" * 3
        for farthest in (False, True):
            packed = lz.compress(data, farthest)
            self.assertLess(len(packed), len(data) // 2)
            self.assertEqual(lz.decompress(packed), (data, len(packed)))
        for unit_size in (4, 8):
            unpacked, _, tree, _ = huffman.decompress(huffman.compress(data, unit_size, None))
            self.assertEqual(unpacked, data)
            self.assertIn(tree, huffman.compress(data[:5], unit_size, tree))

    def test_mistakes(self):
        with self.assertRaisesRegex(DataError, r"instruments\[0\].key: this has to be a number from 0 to 255, not 999"):
            row = {"type": "pcm", "wave": 0, "wave_archive": 0, "key": 999}
            sound.InstrumentBank().encode({"instruments": [row]}, {})
        for text, message in (("jump L_9999", "song.txt:2: there is no label L_9999"),
                              ("note 60 127", "song.txt:2: .*it takes other arguments: note 60 127")):
            with self.assertRaisesRegex(DataError, message):
                sound.Sequence().encode({"file": "song.txt"}, {"song.txt": f"; a song\n{text}".encode()})


if __name__ == "__main__":
    unittest.main()
