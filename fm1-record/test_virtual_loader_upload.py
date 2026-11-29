#!/usr/bin/env python3
"""End-to-end hardware-path test against a virtual WL82 USB loader.

No physical FM-1 and no kernel USB gadget: pyusb and mido are replaced by a
strict in-process device that implements the WL82 mass-storage BOT commands
(INQUIRY, FC0A, FD05, FB01, FB04, FC0C).  The real `fm1_upload.py --device`
path then runs unchanged: bootloader SysEx, enumeration, bank read, patch,
erase, page writes, CRC checks, read-back verify and RUN_APP.

It proves the host tool and the WL82 wire format.  The physical loader's
implementation of that documented protocol is the remaining hardware check.
"""

from __future__ import annotations

import contextlib
import io
import os
import struct
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import fm1_loader
import fm1_upload
import seq64

FLASH_SIZE = 0x100000
BANK = seq64.FILE_ADDR
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FM1_LIVE = Path(os.environ.get(
    "FM1_LIVE", ROOT / "emu-bin/fm1-emu-0.5.1-linux-x86_64/fm1-live"))
V16 = Path(os.environ.get("FM1_V16", ROOT / "research/FM-1-V16.fwsc"))
PATTERN_RAM = 0x01C1F1B8
STEP = 32


class FakeEndpoint:
    def __init__(self, dev, address):
        self.dev = dev
        self.bEndpointAddress = address
        self.rx = bytearray()        # bytes the host writes to us
        self.tx = bytearray()        # bytes we will send to the host
        self._pending = None

    def write(self, data, timeout=0):
        self.rx += data
        self.dev._feed_out(bytes(data))
        return len(data)

    def read(self, length, timeout=0):
        if not self.tx:
            raise RuntimeError("virtual loader: host read with nothing queued")
        n = min(length, len(self.tx))
        out = bytes(self.tx[:n])
        del self.tx[:n]
        return out


class FakeInterface:
    bInterfaceClass = 8
    bInterfaceNumber = 0

    def __init__(self, dev):
        self.dev = dev
        self.eps = [FakeEndpoint(dev, 0x81), FakeEndpoint(dev, 0x01)]

    def __iter__(self):
        return iter(self.eps)


class FakeConfig:
    def __init__(self, intf):
        self.intf = intf

    def __iter__(self):
        return iter([self.intf])

    def __getitem__(self, key):
        return self.intf


class FakeDevice:
    idVendor = 0x4D4A
    idProduct = 0x4155

    def __init__(self, flash: bytes):
        self.flash = bytearray(flash)
        self.present = False
        self.run_app = False
        self.commands = []
        self.intf = FakeInterface(self)
        self.out = self.intf.eps[1]
        self.inp = self.intf.eps[0]
        self._outbuf = bytearray()
        self._cbw = None
        self._expect = 0

    def get_active_configuration(self):
        return FakeConfig(self.intf)

    def is_kernel_driver_active(self, interface):
        return False

    def detach_kernel_driver(self, interface):
        pass

    # ---- BOT device -----------------------------------------------------
    def _feed_out(self, data):
        self._outbuf += data
        while True:
            if self._cbw is None:
                if len(self._outbuf) < 31:
                    return
                cbw = bytes(self._outbuf[:31])
                del self._outbuf[:31]
                sig, tag, transfer, flags, lun, cdblen = struct.unpack_from("<IIIBBB", cbw, 0)
                if sig != 0x43425355:
                    raise RuntimeError("bad CBW signature")
                self._cbw = (tag, transfer, flags, cbw[15:15 + cdblen])
                self._expect = transfer if not (flags & 0x80) else 0
                self._data = bytearray()
                if self._expect == 0:
                    self._run()
                    self._cbw = None
                    continue
            if len(self._outbuf) < self._expect:
                return
            self._data = bytearray(self._outbuf[:self._expect])
            del self._outbuf[:self._expect]
            self._run()
            self._cbw = None

    def _csw(self, tag, status=0):
        self.inp.tx += struct.pack("<IIIB", 0x53425355, tag, 0, status)

    def _reply(self, tag, data=b"", status=0):
        self.inp.tx += data
        self._csw(tag, status)

    def _run(self):
        tag, transfer, flags, cdb = self._cbw
        cmd = (cdb[0] << 8) | cdb[1] if len(cdb) >= 2 else cdb[0] << 8
        self.commands.append(cmd)
        if cdb[0] == 0x12:
            b = bytearray([32] * 36)
            b[8:16] = b"WL82    "
            b[16:32] = b"UDISK           "
            b[32:36] = b"1.00"
            return self._reply(tag, bytes(b))
        if cmd == 0xFC0A:
            return self._reply(tag, bytes([0xFC, 0x0A, 0x03, 0, 0x14, 0x40, 0xEF, 0]) + bytes(8))
        if cmd == 0xFD05:
            addr, length = struct.unpack(">IH", cdb[2:8])
            if addr + length > len(self.flash):
                return self._csw(tag, 1)
            return self._reply(tag, bytes(self.flash[addr:addr + length]))
        if cmd == 0xFB01:
            addr = struct.unpack(">I", cdb[2:6])[0]
            self.flash[addr:addr + 0x1000] = b"\xFF" * 0x1000
            return self._reply(tag, bytes([0xFB, 0x01]) + bytes(14))
        if cmd == 0xFB04:
            addr, length = struct.unpack(">IH", cdb[2:8])
            crc = struct.unpack("<H", cdb[9:11])[0]
            if length == 0 or addr % 0x100 + length > 0x100:
                return self._csw(tag, 1)
            if fm1_loader.crc16_xmodem(bytes(self._data)) != crc:
                return self._csw(tag, 1)
            self.flash[addr:addr + length] = self._data[:length]
            return self._reply(tag)
        if cmd == 0xFC0C:
            self.run_app = True
            self.present = False
            return self._reply(tag, bytes([0xFC, 0x0C]) + bytes(14))
        if cmd == 0xFB08:
            return self._reply(tag, bytes([0xFB, 0x08]) + bytes(14))
        return self._csw(tag, 1)


def install_fakes(dev):
    core = types.ModuleType("usb.core")
    core.find = lambda find_all=False: [dev] if (find_all and dev.present) else (dev if dev.present else None)
    util = types.ModuleType("usb.util")
    util.ENDPOINT_IN = 0x80
    util.endpoint_direction = lambda a: a & 0x80
    util.claim_interface = lambda d, i: None
    util.release_interface = lambda d, i: None
    usb = types.ModuleType("usb")
    usb.core, usb.util = core, util
    sys.modules["usb"], sys.modules["usb.core"], sys.modules["usb.util"] = usb, core, util

    class Msg:
        def __init__(self, *a, **k):
            self.args, self.kw = a, k

    class Out:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def send(self, msg):
            data = msg.kw.get("data", [])
            if data[:4] == [0x22, 0x24, 0x35, 0x7D]:
                dev.present = True

    mido = types.ModuleType("mido")
    mido.get_output_names = lambda: ["FM-1 (virtual)"]
    mido.open_output = lambda name: Out()
    mido.Message = Msg
    sys.modules["mido"] = mido


def fresh_flash() -> bytes:
    """A valid empty bank; used if the emulator is unavailable."""
    f = bytearray([0xFF] * FLASH_SIZE)
    pool = bytes([0xFF] * seq64.POOL_BYTES)
    tail = bytes(seq64.default_tail())
    bank = seq64.build_file(pool, tail)
    f[BANK:BANK + len(bank)] = bank
    return bytes(f)


def boot_base(path: Path) -> None:
    env = os.environ.copy()
    env["FM1_NO_PLAY"] = "1"
    env["FM1_BENCH_KEYS"] = "1200:SEQ,1350:SEQ^"
    subprocess.run([str(FM1_LIVE), "--fwsc", str(V16), "--shot", "3000",
                    "--lcd-only", "--flash", str(path)],
                   cwd=str(FM1_LIVE.parent), env=env,
                   capture_output=True, timeout=180)


def boot_and_read(path: Path, ram: Path) -> list[list[int]]:
    env = os.environ.copy()
    env["FM1_NO_PLAY"] = "1"
    env["FM1_BENCH_KEYS"] = "1200:SEQ,1350:SEQ^"
    env["FM1_DUMPRAM"] = str(ram)
    subprocess.run([str(FM1_LIVE), "--fwsc", str(V16), "--shot", "3000",
                    "--lcd-only", "--flash", str(path)],
                   cwd=str(FM1_LIVE.parent), env=env,
                   capture_output=True, timeout=180)
    data = ram.read_bytes()
    base = PATTERN_RAM - 0x01C00000
    out = []
    for k in range(8):
        s = data[base + k * STEP:base + (k + 1) * STEP]
        n = min(s[30], 9)
        out.append(list(s[0:n]))
    return out


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="fm1-vloader-") as td:
        td = Path(td)
        base = td / "base.bin"
        patched = td / "patched.bin"
        ram = td / "ram.bin"
        if FM1_LIVE.exists() and V16.exists():
            boot_base(base)
            flash = base.read_bytes()
        else:
            print("fm1-live/V16 not found: using a synthetic flash", file=sys.stderr)
            flash = fresh_flash()

        dev = FakeDevice(flash)
        install_fakes(dev)
        args = types.SimpleNamespace(
            pattern_file=str(Path(__file__).with_name("patterns") / "rests.json"),
            pattern=1, flash_image=None, output=None, device=True,
            dump_bank=None, restore_bank=None, port="FM-1 (virtual)",
            timeout=2, loader=None, no_backup=True, dry_run=False,
        )
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = fm1_upload.hardware(args)
        text = out.getvalue()
        print(text.strip())
        if rc != 0:
            print("RESULT: FAIL (hardware path returned an error)", file=sys.stderr)
            return 1
        if not dev.run_app:
            print("RESULT: FAIL (RUN_APP was not issued)", file=sys.stderr)
            return 1
        expected = [0x1200, 0xFC0A, 0xFD05, 0xFB01, 0xFB04, 0xFC0C]
        for cmd in expected:
            if cmd not in dev.commands:
                print(f"RESULT: FAIL (command {cmd:04X} not issued)", file=sys.stderr)
                return 1
        bank = bytes(dev.flash[BANK:BANK + seq64.FILE_BYTES])
        pool, tail = seq64.parse_file(bank)
        step = pool[0:32]
        notes = [step[i] for i in range(step[30])]
        if notes != [72]:
            print(f"RESULT: FAIL (pattern 1 step 1 is {notes})", file=sys.stderr)
            return 1
        if step[20] != 100 or step[31] != 1:
            print("RESULT: FAIL (velocity/end list)", file=sys.stderr)
            return 1
        if pool[32:62] != b"\xFF" * 30 or pool[62] != 0 or pool[63] != 0:
            print("RESULT: FAIL (step 2 is not a true rest)", file=sys.stderr)
            return 1

        patched.write_bytes(dev.flash)
        from collections import Counter
        counts = Counter(dev.commands)
        summary = ", ".join(f"{cmd:04X}x{n}" for cmd, n in sorted(counts.items()))
        print(f"virtual loader commands: {summary}")
        print(f"bank header: {bank[:20].hex(' ')}")
        if FM1_LIVE.exists() and V16.exists():
            got = boot_and_read(patched, ram)
            want = [[72], [], [65, 69], [], [60], [], [64], []]
            ok = got == want
            print("booted V16 steps:", got)
            if not ok:
                print(f"RESULT: FAIL (booted steps differ: {got})", file=sys.stderr)
                return 1
        print("pattern 1 step 1 notes:", notes, "velocity:", step[20], "rest step 2: yes")
        print("RESULT: PASS")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
