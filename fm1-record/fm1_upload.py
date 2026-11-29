#!/usr/bin/env python3
"""Upload patterns to a stock M-VAVE FM-1 V16 without panel fiddling.

This writes the device's own SEQ64 pattern bank, so it creates true rests and
does not need REC or SAVE.  It uses the FM-1's recovery loader (USB mass
storage) only long enough to read/patch/write the 32968-byte pattern file, then
resets back into the normal firmware.

  # offline: patch an emulator flash image
  python3 fm1_upload.py --flash-image flash.bin --pattern 1 pattern.json

  # hardware: plug USB, power on, run
  python3 fm1_upload.py --device --pattern 1 pattern.json

Pattern JSON uses fm1_record's format:
  {"length": 16, "rate": 5, "tempo": 120, "gate": 80, "swing": 50,
   "steps": [{"notes": [60], "velocity": 100}, {"notes": []}, ...]}

An empty step is a true rest here.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys

import seq64


def to_seq64(data: dict) -> seq64.Pattern:
    p = seq64.Pattern(
        length=int(data.get("length", len(data.get("steps", [])))) or len(data.get("steps", [])),
        rate=int(data.get("rate", 5)),
        gate=int(data.get("gate", 80)),
        swing=int(data.get("swing", 50)),
        tempo=int(data.get("tempo", 120)),
        preset=int(data.get("preset", 0)),
    )
    for raw in data.get("steps", []):
        st = seq64.Step(rate=raw.get("rate"))
        st.rate = int(st.rate) if st.rate is not None else None
        vel = int(raw.get("velocity", 100))
        for n in raw.get("notes", []):
            if isinstance(n, int):
                st.notes.append(seq64.Note(n, vel, 0))
            else:
                st.notes.append(seq64.Note(
                    int(n["note"]), int(n.get("velocity", vel)), int(n.get("length", 0))))
        p.steps.append(st)
    return p


def patch_bank(bank: bytes, data: dict, index: int) -> bytes:
    pool, tail = seq64.parse_file(bank)
    p = to_seq64(data)
    seq64.encode_pattern(pool, index, p)
    seq64.update_tail(tail, index, p)
    return seq64.build_file(pool, tail)


def load_pattern(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def backup_bank(bank: bytes, tag: str) -> str:
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = f"fm1-bank-{tag}-{stamp}.bin"
    with open(path, "wb") as f:
        f.write(bank)
    return path


def offline(args) -> int:
    flash = bytearray(open(args.flash_image, "rb").read())
    if len(flash) < seq64.FILE_ADDR + seq64.FILE_BYTES:
        sys.exit("flash image is too small for the SEQ64 bank")
    if args.restore_bank:
        new = open(args.restore_bank, "rb").read()
        if len(new) != seq64.FILE_BYTES:
            sys.exit(f"bank must be {seq64.FILE_BYTES} bytes")
        seq64.parse_file(new)
        flash[seq64.FILE_ADDR:seq64.FILE_ADDR + seq64.FILE_BYTES] = new
        out = args.output or args.flash_image
        with open(out, "wb") as f:
            f.write(flash)
        print(f"restored {len(new)} bytes -> {out}")
        return 0
    raw = bytes(flash[seq64.FILE_ADDR:seq64.FILE_ADDR + seq64.FILE_BYTES])
    try:
        bank = raw
        seq64.parse_file(bank)
        source = "existing"
    except Exception:
        pool = bytes([0xFF] * seq64.POOL_BYTES)
        tail = bytes(seq64.default_tail())
        bank = seq64.build_file(pool, tail)
        source = "default (existing bank was blank/invalid)"
    data = load_pattern(args.pattern_file)
    index = args.pattern - 1
    if not 0 <= index < 16:
        sys.exit("--pattern must be 1..16")
    new = patch_bank(bank, data, index)
    flash[seq64.FILE_ADDR:seq64.FILE_ADDR + seq64.FILE_BYTES] = new
    out = args.output or args.flash_image
    with open(out, "wb") as f:
        f.write(flash)
    print(f"pattern {args.pattern}: {len(new)} bytes, {source} bank -> {out}")
    print(f"header: {new[:20].hex(' ')}")
    return 0


def hardware(args) -> int:
    import fm1_loader
    try:
        proto, transport = fm1_loader.open_loader(
            port_name=args.port, timeout_s=args.timeout, loader_path=args.loader)
    except ImportError as e:
        print(f"error: missing USB dependency ({e}); pip install pyusb mido python-rtmidi",
              file=sys.stderr)
        return 1
    except fm1_loader.LoaderError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"error: could not enter the recovery loader: {e}", file=sys.stderr)
        return 1
    try:
        bank = fm1_loader.read_bank(proto)
        if args.dump_bank:
            with open(args.dump_bank, "wb") as f:
                f.write(bank)
            print(f"read {len(bank)} bytes to {args.dump_bank}")
            proto.run_app()
            print("device reset into the application")
            return 0
        if args.restore_bank:
            new = open(args.restore_bank, "rb").read()
            if len(new) != seq64.FILE_BYTES:
                raise fm1_loader.LoaderError(f"bank must be {seq64.FILE_BYTES} bytes")
            seq64.parse_file(new)
            if not args.no_backup:
                path = backup_bank(bank, "before-restore")
                print(f"backed up current bank to {path}")
            print(f"restoring {len(new)} bytes ...")
            if args.dry_run:
                print("dry run: not writing")
                return 0
            fm1_loader.write_bank(proto, new)
            fm1_loader.verify_bank(proto, new)
            print("verified")
            proto.run_app()
            print("device reset into the application")
            return 0
        try:
            seq64.parse_file(bank)
            source = "existing"
        except Exception:
            pool = bytes([0xFF] * seq64.POOL_BYTES)
            tail = bytes(seq64.default_tail())
            bank = seq64.build_file(pool, tail)
            source = "default (existing bank was blank/invalid)"
        if not args.no_backup:
            path = backup_bank(bank, f"p{args.pattern}")
            print(f"backed up current bank to {path}")
        data = load_pattern(args.pattern_file)
        index = args.pattern - 1
        if not 0 <= index < 16:
            sys.exit("--pattern must be 1..16")
        new = patch_bank(bank, data, index)
        print(f"pattern {args.pattern}: {source} bank, writing {len(new)} bytes ...")
        if args.dry_run:
            print("dry run: not writing")
            return 0
        fm1_loader.write_bank(proto, new)
        fm1_loader.verify_bank(proto, new)
        print("verified")
        proto.run_app()
        print("device reset into the application")
        return 0
    except fm1_loader.LoaderError as e:
        print(f"error: {e}", file=sys.stderr)
        print("If the FM-1 is still in the loader, power-cycle it and retry.",
              file=sys.stderr)
        return 1
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        print("If the FM-1 is still in the loader, power-cycle it and retry.",
              file=sys.stderr)
        return 1
    finally:
        transport.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pattern_file", nargs="?", help="pattern JSON (fm1_record format)")
    ap.add_argument("--pattern", type=int, default=1, help="FM-1 pattern number 1..16 (default 1)")
    ap.add_argument("--flash-image", help="offline: patch this emulator flash image")
    ap.add_argument("--output", help="offline: write a new flash image (default: in place)")
    ap.add_argument("--device", action="store_true", help="hardware: upload over USB")
    ap.add_argument("--dump-bank", metavar="FILE",
                    help="hardware: only read the current SEQ64 bank to FILE, do not write")
    ap.add_argument("--restore-bank", metavar="FILE",
                    help="write a previously dumped SEQ64 bank back (no pattern JSON)")
    ap.add_argument("--port", help="MIDI output name for the loader reboot")
    ap.add_argument("--timeout", type=float, default=20.0, help="seconds to wait for the loader")
    ap.add_argument("--loader", help="path to wl82loader.bin (default: download and verify)")
    ap.add_argument("--no-backup", action="store_true", help="do not save the current bank first")
    ap.add_argument("--dry-run", action="store_true", help="read and build, but do not write")
    args = ap.parse_args(argv)
    if args.flash_image and args.device:
        ap.error("choose --flash-image or --device, not both")
    if not args.flash_image and not args.device:
        ap.error("choose --flash-image (offline) or --device (hardware)")
    if not args.dump_bank and not args.restore_bank and not args.pattern_file:
        ap.error("a pattern JSON file is required unless --dump-bank/--restore-bank is used")
    if args.dump_bank and not args.device:
        ap.error("--dump-bank requires --device")
    if args.dump_bank and args.restore_bank:
        ap.error("choose --dump-bank or --restore-bank")
    if args.restore_bank and not (args.device or args.flash_image):
        ap.error("--restore-bank needs --device or --flash-image")
    return offline(args) if args.flash_image else hardware(args)


if __name__ == "__main__":
    raise SystemExit(main())
