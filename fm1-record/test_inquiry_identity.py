#!/usr/bin/env python3
"""The host side of enumeration, checked against the documented device identity.

The FM-1's download mode is not implemented by anything in the firmware package,
the SPL, or wl82loader.bin -- it is the SoC's mask ROM, which no artifact here
contains. What *is* documented from hardware is the identity that mode shows:

    "WL82 UBOOT1.00"      (MvaveFM1Unbricker, fm1-custom-fw, the unbrick guides)

A USB mass-storage disk's name on the host is the INQUIRY vendor field (bytes
8..15) followed by the product field (bytes 16..31).  So that name fixes the two
fields identify() parses.  This test builds the 36-byte INQUIRY reply those
fields imply and checks that identify() reads it back -- that is the whole of
enumeration on our side of the wire.

It does not, and cannot, show that the mask ROM emits those bytes; that needs the
ROM or a unit.
"""

from __future__ import annotations

import sys

import fm1_loader

# --------------------------------------------------------------------------- help


class InquiryTransport(fm1_loader.ScsiTransport):
    """Answers INQUIRY with a fixed 36-byte reply and records the CDB."""

    def __init__(self, reply: bytes):
        self.reply = reply
        self.calls: list[tuple[bytes, int]] = []

    def execute(self, cdb, input_length=0, output=b""):
        self.calls.append((bytes(cdb), input_length))
        if cdb[0] != 0x12:
            raise AssertionError(f"unexpected opcode {cdb[0]:#04x}")
        if input_length != 36:
            raise AssertionError(f"INQUIRY asked for {input_length} bytes, not 36")
        return self.reply[:input_length]


def inquiry_reply(family: str, product: str, revision: str) -> bytes:
    """The 36-byte INQUIRY reply a USB mass-storage device answers with.

    0..7 are the standard header, 8..15 vendor, 16..31 product, 32..35 revision.
    """
    head = bytes([0x00, 0x80, 0x02, 0x02, 0x20, 0x00, 0x00, 0x00])
    fields = family.encode().ljust(8) + product.encode().ljust(16) + revision.encode().ljust(4)
    assert len(fields) == 28
    return head + fields


def run_identify(reply: bytes) -> fm1_loader.Fm1Identity:
    transport = InquiryTransport(reply)
    ident = fm1_loader.Fm1Protocol(transport).identify()
    return ident, transport


# --------------------------------------------------------------------------- tests


def test_cdb_is_a_36_byte_inquiry():
    _, transport = run_identify(inquiry_reply("WL82", "UBOOT1.00", "1.00"))
    cdb, length = transport.calls[0]
    assert cdb == bytes([0x12, 0, 0, 0, 36, 0]), cdb.hex(" ")
    assert length == 36


def test_download_mode_identity_matches_the_documented_name():
    """'WL82 UBOOT1.00' is vendor 8..15 + product 16..31, which is what we parse."""
    ident, _ = run_identify(inquiry_reply("WL82", "UBOOT1.00", "1.00"))
    assert ident.product == "UBOOT1.00"
    assert ident.revision == "1.00"
    assert ident.needs_loader is True, "a UBOOT1.00 device has to have a loader installed"


def test_udisk_mode_is_recognised_as_self_contained():
    ident, _ = run_identify(inquiry_reply("WL82", "UDISK", "1.00"))
    assert ident.product == "UDISK"
    assert ident.needs_loader is False


def test_the_three_supported_products():
    for product in ("UBOOT1.00", "UDISK", "DEVICE1.00"):
        ident, _ = run_identify(inquiry_reply("WL82", product, "1.00"))
        assert ident.needs_loader == (product == "UBOOT1.00")


def test_a_non_wl82_device_is_refused():
    try:
        run_identify(inquiry_reply("BR17", "UBOOT1.00", "1.00"))
    except fm1_loader.LoaderError as exc:
        assert "WL82" in str(exc)
    else:
        raise AssertionError("a non-WL82 family was accepted")


def test_a_short_inquiry_reply_is_refused():
    transport = InquiryTransport(inquiry_reply("WL82", "UBOOT1.00", "1.00")[:20])
    try:
        fm1_loader.Fm1Protocol(transport).identify()
    except fm1_loader.LoaderError as exc:
        assert "hort" in str(exc)
    else:
        raise AssertionError("a short INQUIRY reply was accepted")


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for test in tests:
        test()
        print(f"ok  {test.__name__}")
    print(f"\n{len(tests)} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
