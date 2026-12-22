"""Sequences (.sseq) and sequence archives (.ssar): music and effects as commands, which decode to text."""
from __future__ import annotations

import struct

from ..base import Codec, DataError, items_of
from ..yamlout import Note
from .header import align, file_header, read_header

# The commands (NitroSDK nitro/snd/common/mml.h), by their byte. The ARM7's sequencer plays them.
SEQ_NAMES = {
    0x80: "wait", 0x81: "prg", 0x93: "open_track", 0x94: "jump", 0x95: "call", 0xB0: "setvar", 0xB1: "addvar",
    0xB2: "subvar", 0xB3: "mulvar", 0xB4: "divvar", 0xB5: "shiftvar", 0xB6: "randvar", 0xB8: "cmp_eq",
    0xB9: "cmp_ge", 0xBA: "cmp_gt", 0xBB: "cmp_le", 0xBC: "cmp_lt", 0xBD: "cmp_ne", 0xC0: "pan", 0xC1: "volume",
    0xC2: "main_volume", 0xC3: "transpose", 0xC4: "pitch_bend", 0xC5: "bend_range", 0xC6: "prio",
    0xC7: "note_wait", 0xC8: "tie", 0xC9: "porta", 0xCA: "mod_depth", 0xCB: "mod_speed", 0xCC: "mod_type",
    0xCD: "mod_range", 0xCE: "porta_sw", 0xCF: "porta_time", 0xD0: "attack", 0xD1: "decay", 0xD2: "sustain",
    0xD3: "release", 0xD4: "loop_start", 0xD5: "volume2", 0xD6: "printvar", 0xD7: "mute", 0xE0: "mod_delay",
    0xE1: "tempo", 0xE3: "sweep_pitch", 0xFC: "loop_end", 0xFD: "ret", 0xFE: "alloc_track", 0xFF: "fin",
}
SEQ_IDS = {v: k for k, v in SEQ_NAMES.items()}
PREFIX_IF, PREFIX_RANDOM, PREFIX_VAR = 0xA2, 0xA0, 0xA1
WITH_LABEL = {SEQ_IDS[name] for name in ("open_track", "jump", "call")}     # their last argument is a place


def label(at: int) -> str:
    return f"L_{at:04X}"


def command_byte(command: list) -> int:
    """The command itself, which stands after its prefixes."""
    return next(part for part in command if isinstance(part, int))


def seq_args(cmd: int) -> tuple[list[str], str | None]:
    """(the arguments before the one a prefix may replace, that one's type or None) of command `cmd`: u8, s16,
    var (a MIDI variable-length number), u24 (an offset into the data: a label), u16."""
    if cmd < 0x80:
        return ["u8"], "var"  # the key is the command; the velocity, the length
    group = cmd & 0xF0
    if group == 0x80:
        return [], "var"
    if cmd == 0x93:
        return ["u8", "u24"], None
    if cmd in (0x94, 0x95):
        return ["u24"], None
    if group == 0xB0:
        return ["u8"], "s16"
    if group in (0xC0, 0xD0):
        return [], "u8"
    if group == 0xE0:
        return [], "s16"
    if cmd == 0xFE:
        return ["u16"], None
    return [], None


def read_var(data: bytes, at: int) -> tuple[int, int]:
    value = 0
    for n in range(4):
        if at + n >= len(data):
            raise DataError("sseq: a number runs past the end")
        b = data[at + n]
        value = value << 7 | b & 0x7F
        if not b & 0x80:
            return value, at + n + 1
    raise DataError("sseq: a number longer than 4 bytes")


def var_bytes(value: int) -> bytes:
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    return bytes(reversed(out))


def read_typed(data: bytes, at: int, kind: str) -> tuple[int, int]:
    size = {"u8": 1, "u16": 2, "s16": 2, "u24": 3}.get(kind)
    if kind == "var":
        return read_var(data, at)
    if at + size > len(data):
        raise DataError("sseq: a command runs past the end")
    if kind == "s16":
        return struct.unpack_from("<h", data, at)[0], at + 2
    return int.from_bytes(data[at:at + size], "little"), at + size


def typed_bytes(value: int, kind: str) -> bytes:
    if kind == "var":
        if not 0 <= value < 1 << 28:
            raise DataError(f"sseq: {value} is not a length 0..2^28")
        return var_bytes(value)
    if kind == "s16":
        return struct.pack("<h", value)
    size = {"u8": 1, "u16": 2, "u24": 3}[kind]
    return value.to_bytes(size, "little")


def seq_disassemble(data: bytes) -> list[tuple[int, list]]:
    """(offset, [prefixes..., the command byte, its argument values]) a command, from the data's start."""
    out, at = [], 0
    while at < len(data):
        start, prefixes = at, []
        cmd = data[at]
        at += 1
        if cmd == PREFIX_IF:
            prefixes.append("if")
            cmd, at = data[at] if at < len(data) else -1, at + 1
        if cmd in (PREFIX_RANDOM, PREFIX_VAR):
            prefixes.append("random" if cmd == PREFIX_RANDOM else "var")
            cmd, at = data[at] if at < len(data) else -1, at + 1
        if cmd < 0:
            raise DataError("sseq: a prefix at the end")
        before, last = seq_args(cmd)
        if ("random" in prefixes or "var" in prefixes) and last is None:
            raise DataError(f"sseq: a prefix before {cmd:#x}, which takes no argument it replaces")
        values = []
        for kind in before:
            v, at = read_typed(data, at, kind)
            values.append(v)
        if "random" in prefixes:
            lo, at = read_typed(data, at, "s16")
            hi, at = read_typed(data, at, "s16")
            values.append(("random", lo, hi))
        elif "var" in prefixes:
            v, at = read_typed(data, at, "u8")
            values.append(("var", v))
        elif last is not None:
            v, at = read_typed(data, at, last)
            if last == "var" and var_bytes(v) != data[at - len(var_bytes(v)):at]:
                raise DataError("sseq: a number not in its shortest form")
            values.append(v)
        out.append((start, [*prefixes, cmd, *values]))
    return out


def decode_commands(data: bytes, start: int, entry_points: set[int], where: str) -> bytes:
    """The commands from `start` to the end of a file as text, with a label at each entry point and each place that a
    command jumps to. Zeros after the last command fill the file up to a multiple of 4: how many of them are zeros and
    how many are commands shows only when the commands are read."""
    for end in range(len(data) - min(3, len(data) - start), len(data) + 1):
        if data[end:].strip(b"\0") or align(end, 4) != len(data):
            continue
        try:
            commands = seq_disassemble(data[start:end])
        except DataError:
            continue
        break
    else:
        raise DataError(f"{where}: commands Kiloflop does not read")
    targets = entry_points | {command[-1] for _, command in commands if command_byte(command) in WITH_LABEL}
    if not targets <= {at for at, _ in commands}:
        raise DataError(f"{where}: a jump or a record leads into the middle of a command")
    lines = []
    for at, command in commands:
        if at in targets:
            lines.append(f"{label(at)}:")
        lines.append("    " + seq_text(command))
    return ("\n".join(lines) + "\n").encode()


def encode_commands(doc: dict, files: dict[str, bytes], start: int) -> tuple[bytes, dict[str, int]]:
    """The bytes of the text that `doc` names, with zeros up to a multiple of 4 of a file where they begin at `start`,
    and the place of each label."""
    name = doc.get("file")
    if name not in files:
        raise DataError(f"file: no sequence text {name!r}")
    try:
        text = files[name].decode("utf-8")
    except UnicodeDecodeError as error:
        raise DataError(f"{name}: not UTF-8 text") from error
    commands, labels, at = [], {}, 0
    for number, line in enumerate(text.splitlines(), 1):
        line, where = line.split(";", 1)[0].strip(), f"{name}:{number}"
        if line.endswith(":"):
            labels[line[:-1]] = at
        elif line:
            commands.append((seq_parse(line, where), where))
            at += len(seq_bytes(*commands[-1], labels=None))
    body = b"".join(seq_bytes(command, where, labels) for command, where in commands)
    return body + bytes(-(start + len(body)) % 4), labels


class Sequence(Codec):
    """A sequence (SSEQ: SNDBinaryFileHeader, a DATA block {u32 the commands' offset (0x1C)} and the commands).
    Each command is a line of text (`sequence.txt`): `<name> <arguments>`, a note `note <key> <velocity>
    <length>`, a jump's, call's or open_track's offset a label (`L_<offset>:` on the command there), the
    prefixes `if` before the name and `random(<min>,<max>)` / `var(<variable>)` in place of the last argument."""

    name = "sseq"
    page = "sound_files"
    media = True
    title = "Sequence: the commands as text"

    def decode(self, data):
        version = read_header(data, b"SSEQ", 1, self.name)
        size, start = struct.unpack_from("<II", data, 0x14)
        if data[0x10:0x14] != b"DATA" or start != 0x1C or size != len(data) - 0x10:
            raise DataError(f"{self.name}: not a sequence that Kiloflop lays out")
        text = decode_commands(data, start, set(), self.name)
        return {"format": self.name, "version": version, "file": "sequence.txt"}, {"sequence.txt": text}

    def encode(self, doc, files):
        body, _ = encode_commands(doc, files, 0x1C)
        return file_header(b"SSEQ", int(doc.get("version", 0x100)), 0x1C + len(body), 1) + b"DATA" + \
            struct.pack("<II", 0xC + len(body), 0x1C) + body


class SequenceArchive(Codec):
    """A sequence archive (SSAR: SNDBinaryFileHeader, a DATA block {u32 the commands' offset, u32 count, a record
    a sequence {u32 its first command's offset from the commands' start, NNSSndSeqParam: u16 bank, u8 volume, u8
    channel priority, u8 player priority, u8 player, 2 zero bytes}}, then the commands all the sequences share,
    zeros to a 4-byte boundary). The records are YAML rows, each naming its first command by its label; the
    commands are text (`sequence.txt`) as a sequence's are, labelled where a record or a jump points."""

    name = "ssar"
    page = "sound_files"
    media = True
    title = "Sequence archive: the sequences' records, the commands as text"
    RECORD = struct.Struct("<IHBBBBH")
    FIELDS = ("bank", "volume", "channel_priority", "player_priority", "player")

    def decode(self, data):
        version = read_header(data, b"SSAR", 1, self.name)
        size, start, count = struct.unpack_from("<III", data, 0x14)
        if data[0x10:0x14] != b"DATA" or size != len(data) - 0x10 or start != 0x20 + self.RECORD.size * count:
            raise DataError(f"{self.name}: not a sequence archive that Kiloflop lays out")
        rows, entry_points = [], set()
        for index, (first, *fields, reserved) in enumerate(self.RECORD.iter_unpack(data[0x20:start])):
            if reserved:
                raise DataError(f"{self.name}: sequence {index} has a reserved field set")
            entry_points.add(first)
            rows.append(Note({"start": label(first), **dict(zip(self.FIELDS, fields, strict=True))}, str(index)))
        text = decode_commands(data, start, entry_points, self.name)
        return {"format": self.name, "version": version, "sequences": rows, "file": "sequence.txt"}, \
            {"sequence.txt": text}

    def encode(self, doc, files):
        rows = items_of(doc, "sequences")
        start = 0x20 + self.RECORD.size * len(rows)
        body, labels = encode_commands(doc, files, start)
        table = b""
        for index, row in enumerate(rows):
            if not isinstance(row, dict) or row.get("start") not in labels:
                raise DataError(f"sequences[{index}]: start (a label of {doc['file']}), {', '.join(self.FIELDS)}")
            try:
                table += self.RECORD.pack(labels[row["start"]], *(int(row[field]) for field in self.FIELDS), 0)
            except (KeyError, TypeError, ValueError, struct.error) as error:
                raise DataError(f"sequences[{index}]: {error}") from error
        return file_header(b"SSAR", int(doc.get("version", 0x100)), start + len(body), 1) + b"DATA" + \
            struct.pack("<III", start - 0x10 + len(body), start, len(rows)) + table + body


def seq_text(c: list) -> str:
    words = ["if"] if "if" in c else []
    cmd = command_byte(c)
    args = []
    for v in c[c.index(cmd) + 1:]:
        if isinstance(v, tuple):
            args.append(f"random({v[1]},{v[2]})" if v[0] == "random" else f"var({v[1]})")
        else:
            args.append(str(v))
    if cmd < 0x80:
        words += ["note", str(cmd)]
    else:
        words.append(SEQ_NAMES.get(cmd, f"cmd_{cmd:02X}"))
    if cmd in WITH_LABEL:
        args[-1] = label(c[-1])
    return " ".join(words + args)


def seq_parse(line: str, where: str) -> list:
    words = line.split()
    prefixes = []
    if words and words[0] == "if":
        prefixes.append(PREFIX_IF)
        words = words[1:]
    if not words:
        raise DataError(f"{where}: no command")
    if words[0] == "note":
        if len(words) < 2 or not words[1].isdigit() or int(words[1]) > 127:
            raise DataError(f"{where}: note <key 0..127> <velocity> <length>")
        cmd, args = int(words[1]), words[2:]
    elif words[0] in SEQ_IDS:
        cmd, args = SEQ_IDS[words[0]], words[1:]
    elif words[0].startswith("cmd_"):
        try:
            cmd = int(words[0][4:], 16)
        except ValueError as e:
            raise DataError(f"{where}: {words[0]!r}") from e
        args = words[1:]
    else:
        raise DataError(f"{where}: no command {words[0]!r}")
    return [prefixes, cmd, args]


def seq_bytes(parsed: list, where: str, labels: dict[str, int] | None) -> bytes:
    """A command's bytes. Without `labels`, any place is 0: that is how long the command is, before they are known."""
    prefixes, cmd, args = parsed
    before, last = seq_args(cmd)
    kinds = before + ([last] if last else [])
    if len(args) != len(kinds):
        raise DataError(f"{where}: {len(kinds)} argument(s), not {len(args)}")
    out = bytearray(prefixes)
    tail = b""
    for i, (kind, word) in enumerate(zip(kinds, args, strict=True)):
        if i == len(before) and (word.startswith("random(") or word.startswith("var(")):
            inner = word[word.index("(") + 1:-1].split(",")
            try:
                values = [int(v) for v in inner]
            except ValueError as e:
                raise DataError(f"{where}: {word!r}") from e
            if word.startswith("random(") and len(values) == 2:
                out.append(PREFIX_RANDOM)
                tail += struct.pack("<hh", *values)
            elif word.startswith("var(") and len(values) == 1:
                out.append(PREFIX_VAR)
                tail += bytes([values[0] & 0xFF])
            else:
                raise DataError(f"{where}: random(<min>,<max>) or var(<variable>), not {word!r}")
            continue
        if kind == "u24" and word.startswith("L_"):
            value = 0 if labels is None else labels.get(word)
            if value is None:
                raise DataError(f"{where}: no label {word}")
        else:
            try:
                value = int(word, 0)
            except ValueError as e:
                raise DataError(f"{where}: {word!r} is not a number") from e
        tail += typed_bytes(value, kind)
    return bytes(out) + bytes([cmd]) + tail
