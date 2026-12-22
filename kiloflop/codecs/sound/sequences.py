"""Sequences (.sseq) and sequence archives (.ssar): music and effects, as commands to the DS's sound program.

    .sseq   u32 0x1C, where the commands are, and the commands
    .ssar   u32 where the commands are, u32 number of sequences, a `STARTS` record for each: its first command and
            how to play it. Then the commands, which all of them share

Both end with zeros up to a multiple of 4. The commands become text, one on a line:

    L_0000:                         a label, for the commands that lead here
        prg 4                       the name, as in the SDK's nitro/snd/common/mml.h, and the arguments
        note 60 127 48              key, velocity, length
        if jump L_0000              only if the last comparison was true
        volume random(90,100)       a random number instead of the last argument, or var(3): the third variable

In the file, a command is a byte and its arguments, each of a kind that depends on the command. `if` and the other two
are bytes before it.
"""
from __future__ import annotations

import re
import struct

from ..base import Codec, DataError, file_of, rows_of
from ..record import Number, Reserved, bytes_at, read_record, record_size, u32, write_record
from ..yamlout import Note
from .file import CONTENTS_AT, read_file, write_file

# How an entry point is played. The archive (archive.py) says the same of a sequence that is a file.
PLAYED_AS = (Number("bank", 2), Number("volume"), Number("channel_priority"), Number("player_priority"),
             Number("player"), Reserved(2))
STARTS = (Number("start", 4), *PLAYED_AS)
TEXT = "sequence.txt"

NAMES = {
    0x80: "wait", 0x81: "prg", 0x93: "open_track", 0x94: "jump", 0x95: "call", 0xB0: "setvar", 0xB1: "addvar",
    0xB2: "subvar", 0xB3: "mulvar", 0xB4: "divvar", 0xB5: "shiftvar", 0xB6: "randvar", 0xB8: "cmp_eq",
    0xB9: "cmp_ge", 0xBA: "cmp_gt", 0xBB: "cmp_le", 0xBC: "cmp_lt", 0xBD: "cmp_ne", 0xC0: "pan", 0xC1: "volume",
    0xC2: "main_volume", 0xC3: "transpose", 0xC4: "pitch_bend", 0xC5: "bend_range", 0xC6: "prio",
    0xC7: "note_wait", 0xC8: "tie", 0xC9: "porta", 0xCA: "mod_depth", 0xCB: "mod_speed", 0xCC: "mod_type",
    0xCD: "mod_range", 0xCE: "porta_sw", 0xCF: "porta_time", 0xD0: "attack", 0xD1: "decay", 0xD2: "sustain",
    0xD3: "release", 0xD4: "loop_start", 0xD5: "volume2", 0xD6: "printvar", 0xD7: "mute", 0xE0: "mod_delay",
    0xE1: "tempo", 0xE3: "sweep_pitch", 0xFC: "loop_end", 0xFD: "ret", 0xFE: "alloc_track", 0xFF: "fin",
}
NUMBERS = {name: number for number, name in NAMES.items()}
IF, REPLACEMENTS = 0xA2, {0xA0: "random", 0xA1: "var"}

# The kinds of arguments: `length` has 7 bits in each byte, the highest first, and bit 7 says that more follow. `place`
# is 3 bytes, counted from the first command. The others are numbers for `struct`.
FORMS = {"byte": struct.Struct("<B"), "short": struct.Struct("<H"), "signed": struct.Struct("<h"),
         "random": struct.Struct("<hh"), "var": struct.Struct("<B")}
REPLACEABLE = ("length", "byte", "signed")


def arguments_of(command: int) -> list[str]:
    if command < 0x80:                                  # a note, and the command is its key
        return ["byte", "length"]
    special = {"open_track": ["byte", "place"], "jump": ["place"], "call": ["place"], "alloc_track": ["short"]}
    by_group = {0x80: ["length"], 0xB0: ["byte", "signed"], 0xC0: ["byte"], 0xD0: ["byte"], 0xE0: ["signed"]}
    return special.get(NAMES.get(command)) or by_group.get(command & 0xF0, [])


def label(place: int) -> str:
    return f"L_{place:04X}"


# ------------------------------------------------------------------------------------------------- from bytes to text

def commands_as_text(data: bytes, start: int, labels: set[str]) -> bytes:
    """All commands from `start` to the end of a file, with the `labels` and those that the commands need."""
    # The zeros at the end could also be commands. As many of them as possible are not.
    for zeros in range(3, -1, -1):
        end = len(data) - zeros
        if end >= start and not any(data[end:]):
            try:
                commands = read_commands(data[start:end])
                break
            except DataError:
                if zeros == 0:
                    raise
    labels = labels | {words[-1] for words in commands.values() if words[-1].startswith("L_")}
    if missing := labels - {label(at) for at in commands}:
        raise DataError(f"sequence: {min(missing)} is in the middle of a command")
    lines = []
    for at, words in commands.items():
        lines += [f"{label(at)}:"] if label(at) in labels else []
        lines.append("    " + " ".join(words))
    return ("\n".join(lines) + "\n").encode()


def read_commands(data: bytes) -> dict[int, list[str]]:
    """The words of each command, by its place."""
    commands, at = {}, 0
    while at < len(data):
        try:
            commands[at], at = read_command(data, at)
        except (IndexError, struct.error):
            raise DataError("sequence: the last command is not complete") from None
    return commands


def read_command(data: bytes, at: int) -> tuple[list[str], int]:
    """The words of the command at `at`, and where the next one starts."""
    words = []
    if data[at] == IF:
        words, at = ["if"], at + 1
    replacement = REPLACEMENTS.get(data[at])
    if replacement:
        at += 1
    command = data[at]
    at += 1
    kinds = arguments_of(command)
    if replacement:
        if not kinds or kinds[-1] not in REPLACEABLE:
            raise DataError(f"sequence: {replacement} before the command {command:#x}")
        kinds = [*kinds[:-1], replacement]
    words += ["note", str(command)] if command < 0x80 else [NAMES.get(command, f"cmd_{command:02X}")]
    for kind in kinds:
        if kind == "length":
            value, at = read_length(data, at)
            words.append(str(value))
        elif kind == "place":
            words.append(label(int.from_bytes(bytes_at(data, at, 3), "little")))
            at += 3
        else:
            numbers = ",".join(map(str, FORMS[kind].unpack_from(data, at)))
            words.append(f"{kind}({numbers})" if kind == replacement else numbers)
            at += FORMS[kind].size
    return words, at


def read_length(data: bytes, at: int) -> tuple[int, int]:
    value, end = 0, at
    while end == at or data[end - 1] & 0x80:
        value = value << 7 | data[end] & 0x7F
        end += 1
    if length_bytes(value) != data[at:end]:
        raise DataError("sequence: a length takes more bytes than it needs")
    return value, end


# ------------------------------------------------------------------------------------------------- from text to bytes

def text_as_commands(doc: dict, files: dict[str, bytes], start: int) -> tuple[bytes, dict[str, int]]:
    """The commands of the text that `doc` names, for a file where they are at `start`, and the place of each label."""
    name = doc.get("file")
    data, labels, jumps = bytearray(), {}, []
    for number, line in enumerate(file_of(files, name, "file").decode("utf-8", "replace").splitlines(), 1):
        line, where = line.partition(";")[0].strip(), f"{name}:{number}"
        if line.endswith(":"):
            labels[line[:-1]] = len(data)
        elif line:
            command, target = write_command(line, where)
            data += command
            if target:
                jumps.append((len(data) - 3, target, where))
    for at, target, where in jumps:
        if target not in labels:
            raise DataError(f"{where}: there is no label {target}")
        data[at:at + 3] = labels[target].to_bytes(3, "little")
    return data + bytes(-(start + len(data)) % 4), labels


def write_command(line: str, where: str) -> tuple[bytes, str | None]:
    """The bytes of a command, and the label it leads to. The place of that is the last 3 bytes, still zeros."""
    words, prefixes, contents, target = line.split(), b"", b"", None
    if words[0] == "if" and len(words) > 1:
        words, prefixes = words[1:], bytes([IF])
    name, *arguments = words
    try:
        if name == "note":
            command = int(arguments.pop(0))
            if not 0 <= command < 0x80:
                raise ValueError("no such key")
        else:
            command = NUMBERS[name] if name in NUMBERS else int(name.partition("cmd_")[2], 16)
        kinds = arguments_of(command)
        for index, (kind, argument) in enumerate(zip(kinds, arguments, strict=True), 1):
            replaced = re.fullmatch(r"(random|var)\((.*)\)", argument)
            if replaced and index == len(kinds) and kind in REPLACEABLE:
                kind, argument = replaced.groups()
                prefixes += bytes(byte for byte, replacement in REPLACEMENTS.items() if replacement == kind)
            if kind == "length":
                contents += length_bytes(int(argument, 0))
            elif kind == "place":
                target = argument
                contents += bytes(3)
            else:
                contents += FORMS[kind].pack(*(int(number, 0) for number in argument.split(",")))
        return prefixes + bytes([command]) + contents, target
    except (ValueError, IndexError, struct.error):
        raise DataError(f"{where}: there is no such command, or it takes other arguments: {line}") from None


def length_bytes(value: int) -> bytes:
    if not 0 <= value < 1 << 28:
        raise DataError(f"sequence: {value} is no length")
    result = [value & 0x7F]
    while value := value >> 7:
        result.insert(0, value & 0x7F | 0x80)
    return bytes(result)


# --------------------------------------------------------------------------------------------------------- the files

class Sequence(Codec):
    name = "sseq"
    page = "sound_files"
    media = True
    title = "Sequence: the commands as text"
    START = CONTENTS_AT + 4

    def decode(self, data):
        version, _ = read_file(data, "SSEQ", "DATA")
        if u32(data, CONTENTS_AT) != self.START:
            raise DataError("SSEQ: the commands are not where they should be")
        text = commands_as_text(data, self.START, set())
        return {"format": self.name, "version": version, "file": TEXT}, {TEXT: text}

    def encode(self, doc, files):
        commands, _ = text_as_commands(doc, files, self.START)
        return write_file("SSEQ", doc, DATA=struct.pack("<I", self.START) + commands)


class SequenceArchive(Codec):
    name = "ssar"
    page = "sound_files"
    media = True
    title = "Sequence archive: the sequences' records, the commands as text"
    RECORDS_AT = CONTENTS_AT + 8

    def decode(self, data):
        version, _ = read_file(data, "SSAR", "DATA")
        start, count = u32(data, CONTENTS_AT), u32(data, CONTENTS_AT + 4)
        size = record_size(STARTS)
        if start != self.RECORDS_AT + size * count:
            raise DataError("SSAR: the commands are not where they should be")
        rows = [read_record(STARTS, data, self.RECORDS_AT + size * index) for index in range(count)]
        for row in rows:
            row["start"] = label(row["start"])
        text = commands_as_text(data, start, {row["start"] for row in rows})
        return {"format": self.name, "version": version,
                "sequences": [Note(row, str(index)) for index, row in enumerate(rows)], "file": TEXT}, {TEXT: text}

    def encode(self, doc, files):
        rows = list(rows_of(doc, "sequences"))
        start = self.RECORDS_AT + record_size(STARTS) * len(rows)
        commands, labels = text_as_commands(doc, files, start)
        records = b""
        for where, row in rows:
            if row.get("start") not in labels:
                raise DataError(f"{where}.start: there is no label {row.get('start')!r} in {doc['file']}")
            records += write_record(STARTS, {**row, "start": labels[row["start"]]}, where)
        return write_file("SSAR", doc, DATA=struct.pack("<II", start, len(rows)) + records + commands)
