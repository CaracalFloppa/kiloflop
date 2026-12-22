"""The DS's sound files, as the SDK's sound library reads them (NitroSystem nnsys/snd/sndarc.h, NitroSDK
nitro/snd/common/*.h):

    archive.py       the sound archive (.sdat), which holds all the others, each by its label
    waves.py         wave archives (.swar) and streams (.strm)
    instruments.py   instrument banks (.sbnk)
    sequences.py     sequences (.sseq) and sequence archives (.ssar)
    header.py        the header that each of them starts with
"""
from .archive import SIGNATURE, SoundArchive
from .header import file_header
from .instruments import InstrumentBank
from .sequences import Sequence, SequenceArchive
from .waves import Stream, WaveArchive, adpcm_decode, adpcm_encode

__all__ = ["SIGNATURE", "InstrumentBank", "Sequence", "SequenceArchive", "SoundArchive", "Stream", "WaveArchive",
           "adpcm_decode", "adpcm_encode", "file_header"]
