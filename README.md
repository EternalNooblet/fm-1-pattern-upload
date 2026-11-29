# FM-1 pattern upload research

Getting sequencer patterns into an M-VAVE FM-1 while keeping M-VAVE's official
V16 firmware.

## Result

Virtual-FM-1's pattern upload uses baud girl's FM-1+VA SysEx, which stock
firmware does not have. Stock V16 instead writes patterns to a `SEQ64` flash
bank. That bank is now decoded and a tool can replace it directly:

- `fm1-record/fm1_upload.py` — reads the FM-1's own `SEQ64` bank, patches a
  pattern, rewrites both CRC32s, writes only the pattern-bank sectors, verifies
  and resets the device.
- No REC and no SAVE are needed. True rests, chords and held notes work.
- The pattern file format and a patched flash image are tested end-to-end
  against official V16 in `fm1-emu`.
- The full `--device` hardware path is tested against a strict in-process WL82
  mass-storage loader: INQUIRY, FC0A, FD05, FB01, FB04 and FC0C all succeed,
  the bank is written and verified, and the resulting flash boots V16 with the
  expected pattern.
- The final physical-unit run is still pending; the tool's protocol and payload
  are proven. Running the real `wl82loader.bin` itself needs the WL82 mask-ROM
  decompressor (see `research/LOADER-PROBE.md`).

There is also a fallback: `fm1-record/fm1_record.py` drives the stock
recorder over MIDI (SEQ/REC/SAVE, filler-note rests).

## SEQ64 format

```
flash 0x0DA000  SEQ64 partition
      0x0E3000  D7Q4 file header (20 bytes)
      0x0E3014  16 x 64 x 32-byte steps (32768 bytes, plain)
      0x0EB014  180-byte settings tail
```

Header: `44 37 51 34`, version 2, length `0x80b4`, CRC32 of the 32948-byte
data, CRC32 of the first 16 header bytes.

A step: notes at `+0..8`, rate at `+10`, note-end list at `+11..`, velocities
at `+20..28`, note count at `+30`, end count at `+31`.

## Quick start

Headless verification, no hardware:

```sh
cd fm1-record
python3 test_seq64_emulator.py
python3 test_virtual_loader_upload.py
python3 test_loader_protocol.py
python3 test_bot_transport.py
python3 test_v16_emulator.py --length 16
```

All pass. `test_virtual_loader_upload.py` runs the real `--device` path against
a strict WL82 mass-storage device and then boots the written bank in V16.

Hardware, plug USB and power on:

```sh
cd fm1-record
python3 fm1_upload.py --device --dump-bank current-bank.bin   # safe read
python3 fm1_upload.py --device --pattern 1 patterns/rests.json
```

After the reboot, press SEQ to see the pattern. See `fm1-record/README.md`
for requirements, safety and recovery.

## What is here

| Path | Contents |
|---|---|
| `fm1-record/` | true upload tool, fallback recorder, tests and docs |
| `research/fm1usb.py` | helper for packed SysEx experiments |
| `research/README.md` | findings, evidence and reproduction notes |

## Excluded from this repo

Large/generated things are intentionally ignored:

- `Virtual-FM-1/`, `fm1-emu/` — third-party checkouts
- `emu-bin/` — emulator release binaries
- `.venv/`
- official firmware packages, RAM dumps, screenshots and release-note files
  under `research/`

Fetch the official V16 package from M-VAVE and the emulator from
[joakimeriksson/fm1-emu](https://github.com/joakimeriksson/fm1-emu) to reproduce
the tests.
