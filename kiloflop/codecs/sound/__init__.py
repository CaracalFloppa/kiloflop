"""The DS's sound files, for the sound library in Nintendo's SDK (NitroSystem's nnsys/snd):

    archive.py       the sound archive (.sdat), which holds all the others, each by its label
    waves.py         recorded sounds: wave archives (.swar) and streams (.strm)
    instruments.py   instrument banks (.sbnk): how waves become the notes of an instrument
    sequences.py     sequences (.sseq) and sequence archives (.ssar): the notes to play
    file.py          what the last four have around their contents
"""
from .archive import SIGNATURE, SoundArchive
from .instruments import InstrumentBank
from .sequences import Sequence, SequenceArchive
from .waves import Stream, WaveArchive

__all__ = ["SIGNATURE", "InstrumentBank", "Sequence", "SequenceArchive", "SoundArchive", "Stream", "WaveArchive"]
