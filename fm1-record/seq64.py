#!/usr/bin/env python3
"""SEQ64 pattern file format for the stock M-VAVE FM-1 V16.

The firmware keeps the 16 patterns as a 32 KiB pool of 64 steps x 32 bytes,
followed by a 180-byte settings tail.  On flash (partition SEQ64, base
0x0DA000) the pattern bank is a small file at +0x9000:

  0x0000  20-byte header
          44 37 51 34 ("D7Q4")
          02 00 00 00 (version 2)
          02 00 b4 80 (0x80b4 = 32948 = pool + tail)
          CRC32(data)        LE
          CRC32(first 16 header bytes) LE
  0x0014  32768-byte pattern pool
  0x8014  180-byte settings tail

A step is 32 bytes:
  +0..8   notes (0xFF = empty)
  +10     step rate / note value
  +11..   note-end list (pitches that end on this step)
  +20..28 velocities
  +30     note count
  +31     end count

The file is written back byte for byte after both CRCs are recomputed.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass, field

SEQ64_BASE = 0x0DA000
FILE_OFFSET = 0x9000
FILE_ADDR = SEQ64_BASE + FILE_OFFSET          # 0x0E3000
HEADER_BYTES = 20
POOL_BYTES = 16 * 64 * 32                     # 32768
TAIL_BYTES = 180
DATA_BYTES = POOL_BYTES + TAIL_BYTES          # 32948
FILE_BYTES = HEADER_BYTES + DATA_BYTES        # 32968
MAGIC = b"D7Q4"
VERSION = 2
DATA_LEN_FIELD = 0x80B4                       # 32948
MAX_STEPS = 64
MAX_NOTES = 9


@dataclass
class Note:
    note: int
    velocity: int = 100
    length: int = 0        # steps held past its own; 0 = ends on its own step


@dataclass
class Step:
    notes: list[Note] = field(default_factory=list)
    rate: int | None = None


@dataclass
class Pattern:
    steps: list[Step] = field(default_factory=list)
    length: int = 0        # 0 = len(steps)
    rate: int = 5
    gate: int = 80
    swing: int = 50
    tempo: int = 120
    preset: int = 0


def defaults() -> "Pattern":
    return Pattern()


def _empty_step() -> bytearray:
    return bytearray([0xFF] * 32)


def _put_end(pool: bytearray, base: int, step_index: int, pitch: int) -> None:
    if step_index < 0 or step_index >= MAX_STEPS:
        return
    at = base + step_index * 32
    s = pool[at:at + 32]
    count = min(s[31], MAX_NOTES)
    for i in range(count):
        if s[11 + i] == pitch:
            return
    if count >= MAX_NOTES:
        return
    s[11 + count] = pitch
    s[31] = count + 1
    pool[at:at + 32] = s


def encode_pattern(pool: bytearray, index: int, pattern: Pattern) -> None:
    """Write one pattern into the 32 KiB pool."""
    if not 0 <= index < 16:
        raise ValueError("pattern index must be 0..15")
    base = index * 2048
    if len(pattern.steps) > MAX_STEPS:
        raise ValueError("a pattern has at most 64 steps")
    for k in range(MAX_STEPS):
        s = _empty_step()
        s[10] = 0xFF
        s[30] = 0
        s[31] = 0
        if k < len(pattern.steps):
            st = pattern.steps[k]
            notes = st.notes[:MAX_NOTES]
            if notes:
                s[10] = pattern.rate if st.rate is None else (st.rate & 0x0F)
            elif st.rate is not None:
                s[10] = st.rate & 0x0F
            for i, n in enumerate(notes):
                if not 0 <= n.note <= 127:
                    raise ValueError(f"pattern {index + 1} step {k + 1}: note out of range")
                if not 1 <= n.velocity <= 127:
                    raise ValueError(f"pattern {index + 1} step {k + 1}: velocity must be 1..127")
                s[i] = n.note
                s[20 + i] = n.velocity
            s[30] = len(notes)
            s[31] = 0
        pool[base + k * 32:base + (k + 1) * 32] = s
    # End lists, after every start note is in place.
    for k in range(MAX_STEPS):
        if k >= len(pattern.steps):
            continue
        for n in pattern.steps[k].notes[:MAX_NOTES]:
            end = k + max(0, n.length)
            _put_end(pool, base, min(end, MAX_STEPS - 1), n.note)


def default_tail() -> bytearray:
    """A valid 180-byte settings tail with neutral pattern settings."""
    t = bytearray([0xFF] * TAIL_BYTES)
    t[0:2] = b"\x02\x00"
    for i in range(16):
        t[0x02 + i] = 80       # gate
        t[0x12 + i] = 50       # swing
        t[0x22 + i] = 5        # rate
        t[0x32 + i] = 16       # length
        t[0x42 + i] = 0        # preset
        struct.pack_into("<H", t, 0x52 + 2 * i, 120)   # tempo
    t[0x72] = 0                # current pattern
    t[0xB2] = 0x04             # observed constant
    t[0xB3] = 0x00
    return t


def update_tail(tail: bytearray, index: int, pattern: Pattern) -> None:
    if len(tail) != TAIL_BYTES:
        raise ValueError("tail must be 180 bytes")
    tail[0x02 + index] = max(5, min(100, pattern.gate))
    tail[0x12 + index] = max(50, min(75, pattern.swing))
    tail[0x22 + index] = max(0, min(9, pattern.rate))
    length = pattern.length or len(pattern.steps)
    tail[0x32 + index] = max(1, min(64, length))
    tail[0x42 + index] = max(0, min(127, pattern.preset))
    struct.pack_into("<H", tail, 0x52 + 2 * index, max(30, min(300, pattern.tempo)))


def build_file(pool: bytes, tail: bytes) -> bytes:
    if len(pool) != POOL_BYTES:
        raise ValueError("pool must be 32768 bytes")
    if len(tail) != TAIL_BYTES:
        raise ValueError("tail must be 180 bytes")
    data = bytes(pool) + bytes(tail)
    header = bytearray(HEADER_BYTES)
    header[0:4] = MAGIC
    struct.pack_into("<I", header, 4, VERSION)
    header[8:10] = b"\x02\x00"
    header[10:12] = struct.pack("<H", DATA_LEN_FIELD)
    struct.pack_into("<I", header, 12, zlib.crc32(data) & 0xFFFFFFFF)
    struct.pack_into("<I", header, 16, zlib.crc32(bytes(header[:16])) & 0xFFFFFFFF)
    return bytes(header) + data


def parse_file(blob: bytes) -> tuple[bytearray, bytearray]:
    if len(blob) < FILE_BYTES:
        raise ValueError(f"short SEQ64 file: {len(blob)} bytes")
    header = blob[:HEADER_BYTES]
    if header[0:4] != MAGIC:
        raise ValueError("not a D7Q4 pattern file")
    data = blob[HEADER_BYTES:HEADER_BYTES + DATA_BYTES]
    if zlib.crc32(data) & 0xFFFFFFFF != struct.unpack_from("<I", header, 12)[0]:
        raise ValueError("pattern data CRC mismatch")
    if zlib.crc32(header[:16]) & 0xFFFFFFFF != struct.unpack_from("<I", header, 16)[0]:
        raise ValueError("pattern header CRC mismatch")
    return bytearray(data[:POOL_BYTES]), bytearray(data[POOL_BYTES:])


def patch_flash(flash: bytes, file_bytes: bytes, addr: int = FILE_ADDR) -> bytes:
    if len(file_bytes) != FILE_BYTES:
        raise ValueError(f"file must be {FILE_BYTES} bytes")
    out = bytearray(flash)
    if addr + len(file_bytes) > len(out):
        raise ValueError("file does not fit in the flash image")
    out[addr:addr + len(file_bytes)] = file_bytes
    return bytes(out)


def read_file_from_flash(flash: bytes, addr: int = FILE_ADDR) -> tuple[bytearray, bytearray]:
    return parse_file(flash[addr:addr + FILE_BYTES])


def pattern_from_json(data: dict, index: int = 0) -> Pattern:
    """Build a Pattern from fm1_record's step JSON, including true rests."""
    p = Pattern(
        length=int(data.get("length", len(data.get("steps", [])))) or len(data.get("steps", [])),
        rate=int(data.get("rate", 5)),
        gate=int(data.get("gate", 80)),
        swing=int(data.get("swing", 50)),
        tempo=int(data.get("tempo", 120)),
        preset=int(data.get("preset", 0)),
    )
    for raw in data.get("steps", []):
        st = Step(rate=raw.get("rate"))
        st.rate = int(st.rate) if st.rate is not None else None
        vel = int(raw.get("velocity", 100))
        for n in raw.get("notes", []):
            if isinstance(n, int):
                st.notes.append(Note(n, vel))
            else:
                st.notes.append(Note(int(n["note"]), int(n.get("velocity", vel)), int(n.get("length", 0))))
        p.steps.append(st)
    return p
