#!/usr/bin/env python3
"""Offline checks for the WL82 loader wire format (no USB hardware needed)."""

from __future__ import annotations

import hashlib
import struct
import sys

import fm1_loader
import seq64


class FakeScsi(fm1_loader.ScsiTransport):
    def __init__(self, reply=None, flash=None):
        self.commands = []
        self.reply = reply
        self.flash = flash

    def execute(self, cdb, input_length=0, output=b""):
        self.commands.append((bytes(cdb), input_length, bytes(output)))
        if self.reply:
            return self.reply(bytes(cdb), input_length, bytes(output))
        if cdb[0] == 0xFD and cdb[1] == 0x05:
            addr = struct.unpack(">I", cdb[2:6])[0]
            length = struct.unpack(">H", cdb[6:8])[0]
            if self.flash is None:
                return bytes(length)
            return self.flash[addr:addr + length]
        if self.flash is not None and cdb[0] == 0xFB and cdb[1] == 0x04:
            addr = struct.unpack(">I", cdb[2:6])[0]
            length = struct.unpack(">H", cdb[6:8])[0]
            self.flash[addr:addr + length] = output
            return b""
        if self.flash is not None and cdb[0] == 0xFB and cdb[1] == 0x01:
            addr = struct.unpack(">I", cdb[2:6])[0]
            self.flash[addr:addr + 4096] = b"\xFF" * 4096
            return bytes([0xFB, 0x01]) + bytes(14)
        if cdb[0] == 0x12:
            b = bytearray([32] * 36)
            b[8:16] = b"WL82    "
            b[16:32] = b"UBOOT1.00       "
            b[32:36] = b"1.00"
            return bytes(b)
        if cdb[0] == 0xFC and cdb[1] == 0x0A:
            return bytes([0xFC, 0x0A, 3, 0, 0x18, 0x40, 0xEF, 0]) + bytes(8)
        return bytes(cdb[:2]) + bytes(14)


def check(cond, msg):
    if not cond:
        raise SystemExit("FAIL: " + msg)


def main() -> int:
    # Known CRC-16/XMODEM vector.
    check(fm1_loader.crc16_xmodem(b"123456789") == 0x31C3, "CRC-16/XMODEM")

    # Read descriptor: big-endian address/length, 0xFF padding.
    fake = FakeScsi()
    fm1_loader.Fm1Protocol(fake).read_flash(0x12345678, 256)
    cdb, n, out = fake.commands[-1]
    check(cdb == bytes([0xFD, 5, 0x12, 0x34, 0x56, 0x78, 1, 0]) + b"\xFF" * 8, "read CDB")
    check(n == 256 and out == b"", "read transfer")

    # Write descriptor: CRC-16/XMODEM little-endian after address/length.
    fake = FakeScsi()
    page = bytes(range(256))
    fm1_loader.Fm1Protocol(fake).write_page(0x0E3000, page)
    cdb, n, out = fake.commands[-1]
    crc = fm1_loader.crc16_xmodem(page)
    expected = bytes([0xFB, 4, 0x00, 0x0E, 0x30, 0x00, 1, 0, 0, crc & 0xFF, crc >> 8]) + b"\xFF" * 5
    check(cdb == expected, "write CDB")
    check(out == page and n == 0, "write payload")

    # Erase and reset.
    fake = FakeScsi()
    fm1_loader.Fm1Protocol(fake).erase_sector(0x0E3000)
    check(fake.commands[-1][0] == bytes([0xFB, 1, 0x00, 0x0E, 0x30, 0x00]) + b"\xFF" * 10, "erase CDB")
    fake.commands.clear()
    fm1_loader.Fm1Protocol(fake).run_app()
    check(fake.commands[-1][0] == bytes([0xFC, 0x0C, 0, 0, 0, 1]) + b"\xFF" * 10, "run-app CDB")

    # File builder: header CRCs and round-trip.
    pool = bytearray([0xFF] * seq64.POOL_BYTES)
    tail = bytearray(seq64.default_tail())
    data = seq64.build_file(pool, tail)
    check(len(data) == seq64.FILE_BYTES, "file size")
    check(data[:4] == b"D7Q4", "magic")
    seq64.parse_file(data)
    check(struct.unpack_from("<I", data, 8)[0] == 0x80B40002, "version/length field")

    # Write-bank erases every sector it touches and programs only the file.
    flash = bytearray(b"\xAA" * 0x100000)
    fake = FakeScsi(flash=flash)
    proto = fm1_loader.Fm1Protocol(fake)
    fm1_loader.write_bank(proto, data)
    fam = [c for c in fake.commands if c[0][0] == 0xFB and c[0][1] == 1]
    check(len(fam) == 9, f"erase count {len(fam)}")
    check(fake.flash[seq64.FILE_ADDR:seq64.FILE_ADDR + len(data)] == data, "bank written")
    check(fake.flash[seq64.FILE_ADDR - 1] == 0xAA, "byte before bank untouched")
    check(fake.flash[0x0EC000] == 0xAA, "next sector untouched")

    # Loader blob hash, if present.
    if len(sys.argv) > 1:
        blob = open(sys.argv[1], "rb").read()
        check(hashlib.sha256(blob).hexdigest() == fm1_loader.LOADER_SHA256, "loader hash")

    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
