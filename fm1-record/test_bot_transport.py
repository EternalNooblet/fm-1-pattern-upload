#!/usr/bin/env python3
"""Offline BOT wrapper test: CBW/CSW framing and short USB reads, no hardware."""

from __future__ import annotations

import struct
import sys
import types

import fm1_loader


class FakeEp:
    def __init__(self, out=None, address=0x01):
        self.bEndpointAddress = address
        self.out = out if out is not None else bytearray()
        self.queue = []

    def write(self, data, timeout=0):
        n = min(7, len(data))          # force a short write
        self.out += data[:n]
        return n

    def read(self, length, timeout=0):
        if not self.queue:
            raise RuntimeError("no data")
        chunk = self.queue.pop(0)
        return chunk[:length]


class FakeDev:
    def __init__(self):
        self.out_ep = FakeEp(address=0x01)
        self.in_ep = FakeEp(address=0x81)
        self.claimed = False

    def get_active_configuration(self):
        return {(0, 0): [self.in_ep, self.out_ep]}

    def is_kernel_driver_active(self, interface):
        return False

    def detach_kernel_driver(self, interface):
        pass


class FakeUtil(types.ModuleType):
    ENDPOINT_IN = 0x80

    def endpoint_direction(self, address):
        return address & 0x80

    def claim_interface(self, dev, interface):
        dev.claimed = True

    def release_interface(self, dev, interface):
        dev.claimed = False


def install_fake_usb(dev):
    usb = types.ModuleType("usb")
    core = types.ModuleType("usb.core")
    util = FakeUtil("usb.util")
    usb.core = core
    usb.util = util
    sys.modules["usb"] = usb
    sys.modules["usb.core"] = core
    sys.modules["usb.util"] = util


def csw(tag, status=0):
    return struct.pack("<IIIB", 0x53425355, tag, 0, status)


def main() -> int:
    dev = FakeDev()
    install_fake_usb(dev)
    t = fm1_loader.UsbBotTransport(dev, 0)
    assert dev.claimed

    # A 36-byte INQUIRY, delivered in two short packets, then the CSW.
    inquiry = bytes([32] * 36)
    dev.in_ep.queue = [inquiry[:16], inquiry[16:], csw(1)]
    data = t.execute(bytes([0x12, 0, 0, 0, 36, 0]), 36)
    assert data == inquiry
    cbw = bytes(dev.out_ep.out)
    assert len(cbw) == 31
    sig, tag, transfer, flags, lun, cdblen = struct.unpack_from("<IIIBBB", cbw, 0)
    assert (sig, tag, transfer, flags, lun, cdblen) == (0x43425355, 1, 36, 0x80, 0, 6)
    assert cbw[15:21] == bytes([0x12, 0, 0, 0, 36, 0])

    # A 256-byte OUT page with the CSW after it.
    dev.out_ep.out.clear()
    dev.in_ep.queue = [csw(2)]
    page = bytes(range(256))
    t.execute(fm1_loader.command_descriptor(0xFB04), output=page)
    blob = bytes(dev.out_ep.out)
    # CBW (31) + data (256), written in short chunks by FakeEp.
    assert len(blob) == 31 + 256
    assert blob[31:] == page

    t.close()
    assert not dev.claimed
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
