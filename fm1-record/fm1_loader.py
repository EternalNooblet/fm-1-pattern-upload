#!/usr/bin/env python3
"""USB recovery-loader access for the stock M-VAVE FM-1.

The stock V16 firmware can be asked to restart into its JieLi/WL82 recovery
loader with the SysEx ``F0 22 24 35 7D F7``.  In that mode it is a USB Mass
Storage Bulk-Only-Transport device with JieLi vendor SCSI commands for raw SPI
NOR flash access.  This module implements the small subset needed to read,
erase and program the SEQ64 pattern bank, then reset back into the app.

Protocol source: workeffortwaste/fm1-backup-restore (tested Android app),
whose Fm1Protocol/BotTransport implement the same WL82 commands.

Hardware use needs pyusb and permission to open the USB device; the pattern
file format itself is tested in fm1-emu without hardware.
"""

from __future__ import annotations

import hashlib
import os
import struct
import time
from dataclasses import dataclass

FILE_ADDR = 0x0E3000
FILE_BYTES = 32968
SECTOR_SIZE = 4096
PAGE_SIZE = 256
LOADER_ADDRESS = 0x1C02000
LOADER_SHA256 = "d41da6126760c9d66660bcc0cac8d27d221806c5e369a8036921efe68dca5376"
LOADER_URL = (
    "https://raw.githubusercontent.com/workeffortwaste/fm1-backup-restore/"
    "main/app/src/main/assets/loaderblobs/usb/wl82loader.bin"
)


class LoaderError(RuntimeError):
    pass


def crc16_xmodem(data: bytes, initial: int = 0) -> int:
    crc = initial
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ (0x1021 if crc & 0x8000 else 0)) & 0xFFFF
    return crc


def command_descriptor(command: int, args: bytes = b"") -> bytes:
    if len(args) > 14:
        raise ValueError("JieLi command arguments too long")
    return bytes([(command >> 8) & 0xFF, command & 0xFF]) + args + b"\xFF" * (14 - len(args))


def address_length(address: int, length: int) -> bytes:
    return struct.pack(">IH", address & 0xFFFFFFFF, length)


# --------------------------------------------------------------------------- SCSI


class ScsiTransport:
    """One SCSI command, with at most one data direction."""

    def execute(self, cdb: bytes, input_length: int = 0, output: bytes = b"") -> bytes:
        raise NotImplementedError


@dataclass
class Fm1Identity:
    product: str
    revision: str

    @property
    def needs_loader(self) -> bool:
        return self.product == "UBOOT1.00"


class Fm1Protocol:
    def __init__(self, transport: ScsiTransport):
        self.t = transport

    def _response(self, command: int, args: bytes = b"") -> bytes:
        data = self.t.execute(command_descriptor(command, args), 16)
        if len(data) != 16 or data[0:2] != bytes([(command >> 8) & 0xFF, command & 0xFF]):
            raise LoaderError(f"unexpected reply to JieLi command {command:04X}")
        return data[2:16]

    def identify(self) -> Fm1Identity:
        data = self.t.execute(bytes([0x12, 0, 0, 0, 36, 0]), 36)
        if len(data) != 36:
            raise LoaderError("short INQUIRY reply")
        family = data[8:16].decode("ascii", "replace").strip()
        product = data[16:32].decode("ascii", "replace").strip()
        revision = data[32:36].decode("ascii", "replace").strip()
        if family.upper() != "WL82":
            raise LoaderError(f"not a WL82 loader (family {family!r})")
        if not product.startswith(("UBOOT", "UDISK", "DEVICE")):
            raise LoaderError(f"unsupported download mode {product!r}")
        return Fm1Identity(product, revision)

    def flash_info(self) -> tuple[int, int]:
        data = self._response(0xFC0A)
        target = data[0]
        jedec = struct.unpack_from("<I", data, 2)[0]
        return target, jedec

    def require_fm1_nor(self) -> None:
        target, jedec = self.flash_info()
        manufacturer = (jedec >> 16) & 0xFF
        memory_type = (jedec >> 8) & 0xFF
        density = jedec & 0xFF
        if target not in (0x03, 0x16):
            raise LoaderError(f"unsupported flash target type 0x{target:02X}")
        if not (manufacturer and memory_type and manufacturer != 0xFF and memory_type != 0xFF):
            raise LoaderError(f"implausible flash JEDEC id 0x{jedec:08X}")
        if density not in range(16, 29):
            raise LoaderError(f"implausible flash density code 0x{density:02X}")

    def read_flash(self, address: int, length: int) -> bytes:
        if not 1 <= length <= 256:
            raise ValueError("flash read length must be 1..256")
        data = self.t.execute(
            command_descriptor(0xFD05, address_length(address, length)), length)
        if len(data) != length:
            raise LoaderError(f"short flash read at 0x{address:08X}")
        return data

    def read_block(self, address: int, length: int) -> bytes:
        out = bytearray()
        while len(out) < length:
            n = min(PAGE_SIZE, length - len(out))
            out += self.read_flash(address + len(out), n)
        return bytes(out)

    def erase_sector(self, address: int) -> None:
        if address % SECTOR_SIZE:
            raise ValueError("erase address must be sector aligned")
        if address < 0x4000 or address > 0x100000 - SECTOR_SIZE:
            raise ValueError("erase address outside writable flash")
        self._response(0xFB01, struct.pack(">I", address))

    def write_page(self, address: int, data: bytes) -> None:
        if not 1 <= len(data) <= PAGE_SIZE:
            raise ValueError("page write length must be 1..256")
        if address % PAGE_SIZE + len(data) > PAGE_SIZE:
            raise ValueError("page write crosses a 256-byte page")
        crc = crc16_xmodem(data)
        args = address_length(address, len(data)) + bytes([0, crc & 0xFF, (crc >> 8) & 0xFF])
        self.t.execute(command_descriptor(0xFB04, args), output=data)

    def write_block(self, address: int, data: bytes) -> None:
        for i in range(0, len(data), PAGE_SIZE):
            self.write_page(address + i, data[i:i + PAGE_SIZE])

    def upload_loader(self, blob: bytes) -> None:
        for off in range(0, len(blob), 512):
            block = blob[off:off + 512]
            crc = crc16_xmodem(block)
            args = address_length(LOADER_ADDRESS + off, len(block)) + bytes(
                [0, crc & 0xFF, (crc >> 8) & 0xFF])
            self.t.execute(command_descriptor(0xFB06, args), output=block)

    def start_loader(self) -> None:
        self._response(0xFB08, struct.pack(">IH", LOADER_ADDRESS, 1))

    def run_app(self) -> None:
        # The device may disconnect before replying.
        try:
            self._response(0xFC0C, bytes([0, 0, 0, 1]))
        except Exception:
            pass


# --------------------------------------------------------------------------- BOT/USB


class UsbBotTransport(ScsiTransport):
    """USB Mass Storage Bulk-Only Transport over pyusb."""

    def __init__(self, dev, interface: int = 0):
        import usb.core  # type: ignore
        import usb.util  # type: ignore

        self.dev = dev
        self.interface = interface
        self._usb_util = usb.util
        cfg = dev.get_active_configuration()
        intf = cfg[(interface, 0)]
        self.ep_in = None
        self.ep_out = None
        for ep in intf:
            if usb.util.endpoint_direction(ep.bEndpointAddress) == usb.util.ENDPOINT_IN:
                self.ep_in = ep
            else:
                self.ep_out = ep
        if self.ep_in is None or self.ep_out is None:
            raise LoaderError("mass-storage interface has no bulk endpoints")
        try:
            if dev.is_kernel_driver_active(interface):
                dev.detach_kernel_driver(interface)
        except Exception:
            pass
        usb.util.claim_interface(dev, interface)
        self.tag = 1

    def _write(self, data: bytes) -> None:
        off = 0
        while off < len(data):
            n = self.ep_out.write(data[off:], timeout=5000)
            if not n:
                raise LoaderError("USB bulk write stalled")
            off += n

    def _read(self, length: int) -> bytes:
        out = bytearray()
        while len(out) < length:
            chunk = self.ep_in.read(length - len(out), timeout=5000)
            if not chunk:
                raise LoaderError("USB bulk read timed out")
            out += chunk
        return bytes(out)

    def execute(self, cdb: bytes, input_length: int = 0, output: bytes = b"") -> bytes:
        tag = self.tag
        self.tag = 1 if self.tag >= 0xFFFFFFFF else self.tag + 1
        transfer = len(output) if output else input_length
        cbw = struct.pack("<IIIBBB", 0x43425355, tag, transfer,
                          0x80 if input_length else 0, 0, len(cdb))
        cbw += cdb.ljust(16, b"\x00")
        self._write(cbw)
        if output:
            self._write(output)
        data = b""
        if input_length:
            data = self._read(input_length)
        csw = self._read(13)
        if len(csw) != 13:
            raise LoaderError("short BOT status")
        sig, rtag, residue, status = struct.unpack("<IIIB", csw)
        if sig != 0x53425355 or rtag != tag or residue != 0 or status != 0:
            raise LoaderError(
                f"BOT command failed (sig={sig:08X} tag={rtag} residue={residue} status={status})")
        return data

    def close(self) -> None:
        try:
            self._usb_util.release_interface(self.dev, self.interface)
        except Exception:
            pass


# --------------------------------------------------------------------------- entry


def find_loader_device(timeout_s: float = 20.0):
    """Wait for a supported USB mass-storage device to appear and return it."""
    import usb.core  # type: ignore

    known = {
        (0x4C4A, 0xC755),   # FM-1 normal mode
        (0x4D4A, 0x4155),   # FM-1 / WL82 loader
        (0x1209, 0x0001),
        (0x3654, 0x7756),
        (0x4353, 0xB64B),
    }
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        found = []
        for dev in usb.core.find(find_all=True):
            if (getattr(dev, "idVendor", None), getattr(dev, "idProduct", None)) not in known:
                continue
            try:
                cfg = dev.get_active_configuration()
            except Exception:
                continue
            for intf in cfg:
                if intf.bInterfaceClass == 8:   # mass storage
                    found.append((dev, intf.bInterfaceNumber))
                    break
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise LoaderError("more than one supported mass-storage device is connected")
        time.sleep(0.25)
    raise LoaderError("the FM-1 did not appear as a USB mass-storage device")


def send_bootloader_sysex(port_name: str | None = None) -> None:
    """Ask the normal-mode FM-1 to restart into its recovery loader."""
    try:
        import mido  # type: ignore
    except ImportError as e:
        raise LoaderError("mido is required to enter loader mode: pip install mido python-rtmidi") from e
    names = mido.get_output_names()
    if not names:
        raise LoaderError("no MIDI outputs found")
    if port_name:
        matches = [n for n in names if port_name.lower() in n.lower()]
        if not matches:
            raise LoaderError(f"no MIDI output matches {port_name!r}; available: {names}")
        name = matches[0]
    else:
        matches = [n for n in names if "fm-1" in n.lower() or "fm1" in n.lower()]
        if not matches:
            raise LoaderError(
                "no FM-1 MIDI output found; use --port. Available: " + ", ".join(names))
        name = matches[0]
    with mido.open_output(name) as out:
        out.send(mido.Message("sysex", data=[0x22, 0x24, 0x35, 0x7D]))


def fetch_loader(path: str | None = None) -> bytes:
    if path and os.path.exists(path):
        blob = open(path, "rb").read()
    else:
        import urllib.request
        with urllib.request.urlopen(LOADER_URL, timeout=30) as r:
            blob = r.read()
    if hashlib.sha256(blob).hexdigest() != LOADER_SHA256:
        raise LoaderError("loader blob hash mismatch; refusing to use it")
    return blob


def open_loader(port_name: str | None = None, timeout_s: float = 20.0,
                loader_path: str | None = None) -> tuple[Fm1Protocol, UsbBotTransport]:
    """Send the reboot, wait for mass storage, upload the RAM loader if needed."""
    send_bootloader_sysex(port_name)
    dev, interface = find_loader_device(timeout_s)
    transport = UsbBotTransport(dev, interface)
    proto = Fm1Protocol(transport)
    ident = proto.identify()
    if ident.needs_loader:
        proto.upload_loader(fetch_loader(loader_path))
        proto.start_loader()
        # The RAM loader re-enumerates; reopen once it is back.
        time.sleep(2.0)
        transport.close()
        dev, interface = find_loader_device(timeout_s)
        transport = UsbBotTransport(dev, interface)
        proto = Fm1Protocol(transport)
        ident = proto.identify()
    if ident.product.startswith("UBOOT"):
        raise LoaderError("still in ROM loader after uploading the RAM loader")
    proto.require_fm1_nor()
    return proto, transport


def read_bank(proto: Fm1Protocol, addr: int = FILE_ADDR) -> bytes:
    return proto.read_block(addr, FILE_BYTES)


def write_bank(proto: Fm1Protocol, data: bytes, addr: int = FILE_ADDR) -> None:
    if len(data) != FILE_BYTES:
        raise ValueError(f"bank must be {FILE_BYTES} bytes")
    end = addr + len(data)
    first_sector = addr - (addr % SECTOR_SIZE)
    last_sector = (end - 1) - ((end - 1) % SECTOR_SIZE)
    for sector in range(first_sector, last_sector + 1, SECTOR_SIZE):
        proto.erase_sector(sector)
    proto.write_block(addr, data)


def verify_bank(proto: Fm1Protocol, expected: bytes, addr: int = FILE_ADDR) -> None:
    actual = proto.read_block(addr, len(expected))
    if actual != expected:
        for i, (a, b) in enumerate(zip(actual, expected)):
            if a != b:
                raise LoaderError(f"verify mismatch at 0x{addr + i:08X}: {a:02X} != {b:02X}")
        raise LoaderError("verify length mismatch")
