# Findings

## 1. How Virtual-FM-1 uploads patterns

Virtual-FM-1's pattern sync is implemented in:

- `firmwares/fm1_common/Fm1Seq.cpp`
- `firmwares/baudgirl_fm1va/FmVaFirmware.cpp`
- `core/Fm1Session.cpp`

It uses baud girl's FM-1+VA SysEx space:

| Purpose | Message |
|---|---|
| Read pattern | `F0 43 00 7D 11 <addr:5x7> <len:2x7> <sum> F7` |
| Write 8 steps | `F0 43 00 7D 20 <pattern> <part> <save> <len> <rate> <tempo> <gate> <swing> <voice> 8×step <sum> F7` |
| Write whole steps | `F0 43 00 7D 22 …` (FM-1_096+) |
| Write locks | `F0 43 00 7D 21 …` |

The plugin asks the firmware profile for `Feature::WritePatterns`; the stock
profile (`firmwares/fm1_stock/StockFirmware.cpp`) returns false.

## 2. Stock V16 does not have that command space

Official V16 accepts:

- notes, CC 0–23 on the FX channel, program change, pitch bend, aftertouch
- real-time clock/start/stop
- `F0 43 10 pp qq vv F7` — DX7 parameter change
- `F0 43 0n 00 01 1B …` — DX7 single voice
- `F0 43 0n 09 20 00 …` — DX7 32-voice bank
- `F0 22 24 36 …` — Voice 2 on/off/preset/level
- `F0 22 24 35 …` — loader/update
- `F0 35 59 …` / packed `00 59 …` vendor/updater channel

The V16 updater/vendor object table has only:

- object 4 — a 176-byte settings block (includes per-pattern length, tempo,
  gate, swing, rate, preset)
- object 5 — 16 KiB preset banks, plus a raw read of the stored-data area
- object 8 — a 24-character text record

There is no object or command that writes pattern steps.

### Emulator confirmation

Official V16 (`FM-1_016`, SHA-256
`d017fb65e70aca97ee29d944470c3515a74581df5c0576bf70de917c7b2b61d5`)
was run in `fm1-emu`. A valid two-part `F0 43 00 7D 20 …` pattern write was sent
over the emulated USB-MIDI port. The device sent no reply and nothing changed.

## 3. Stock V16 pattern storage (`SEQ64`)

Stock V16 writes the 16 patterns to the `SEQ64` flash partition at
`0x0DA000`. The live bank is a 32968-byte file at `0x0E3000`:

```
0x0E3000  20-byte header: "D7Q4", version 2, length 0x80b4,
          CRC32(data), CRC32(first 16 header bytes)
0x0E3014  32768 bytes: 16 patterns x 64 steps x 32 bytes (plain)
0x0EB014  180-byte settings tail (gate/swing/rate/length/preset/tempo/...)
```

A step is 32 bytes: notes `+0..8`, rate `+10`, note-end list `+11..`,
velocities `+20..28`, note count `+30`, end count `+31`. An empty step is a
true rest. A note held across steps puts its pitch in the end list of the step
where it ends.

The 180-byte tail is the per-pattern settings block. It can be copied from the
device and patched in place.

This is the format `fm1-record/seq64.py` and `fm1-record/fm1_upload.py` use.
A patched flash image with this file boots in official V16 and loads the exact
notes, rests, chords and held notes.

## 3a. What stock V16 does at runtime

With SEQ open and REC armed, incoming notes are recorded into the selected
pattern. Each note or chord release advances one step.

Measured on V16 in `fm1-emu`:

- 16-step and 64-step patterns record correctly.
- Chords record (tested with two notes; the step layout has nine note slots).
- Per-note velocity records.
- Notes below MIDI 28 are rejected.
- Velocity 0 is ignored; it does not advance or create a rest.
- Bare note-off is ignored.
- CC 120/123/64 do not create rests.
- The recorder is not driven by MIDI clock; it advances on note/chord release.
- Entering SEQ causes the firmware to write the `SEQ64` bank; a normal
  power-off/SEQ exit did not, in the emulator, save a recorded pattern without
  the panel SAVE flow.

The recorder is still the fallback (`fm1-record/fm1_record.py`). The true
upload path writes `SEQ64` directly and does not need REC/SAVE.

## 4. Rest limitation (recorder only)

The stock **recorder** has no rest message. The fallback `fm1_record.py` uses
MIDI note 28 at velocity 1 as a filler. The true upload path does not have this
limitation: an empty step in `SEQ64` is a real rest.

## 5. Reproducing

Download:

- official V16 `FM-1.fwsc` from M-VAVE
- `fm1-live` / `fm1-emu` from https://github.com/joakimeriksson/fm1-emu

Run:

```sh
cd fm1-record
FM1_V16=/path/to/FM-1.fwsc FM1_LIVE=/path/to/fm1-live \
  python3 test_seq64_emulator.py
python3 test_loader_protocol.py
python3 test_bot_transport.py
FM1_V16=/path/to/FM-1.fwsc FM1_LIVE=/path/to/fm1-live \
  python3 test_v16_emulator.py --length 16
FM1_V16=/path/to/FM-1.fwsc FM1_LIVE=/path/to/fm1-live \
  python3 test_v16_emulator.py --length 64
```

Hardware, plug USB and power on:

```sh
python3 fm1_upload.py --device --dump-bank current-bank.bin
python3 fm1_upload.py --device --pattern 1 patterns/rests.json
```

## 5. Proving the hardware path without the hardware

`fm1-record/test_virtual_loader_upload.py` replaces pyusb/mido with a strict
in-process WL82 mass-storage device. The real `fm1_upload.py --device` code
path runs unchanged:

```
INQUIRY x1, FC0A x1, FD05 x258, FB01 x9, FB04 x129, FC0C x1
```

It reads the bank, patches pattern 1, erases nine 4 KiB sectors, writes 129
pages with CRC-16/XMODEM checks, reads the whole bank back, and issues RUN_APP.
The resulting flash boots official V16 in `fm1-emu` with:

```
[[72], [], [65, 69], [], [60], [], [64], []]
```

and the SEQ screen shows steps 1/3/5/7 filled, Steps 8.

The virtual device implements the documented JieLi WL82 v2 protocol (the same
one `fm1-backup-restore` uses on FM-1 hardware). The remaining physical-only
unknown is the stock loader's implementation of that protocol, not the host
tool, the bank format or the write sequence. See
[`LOADER-PROBE.md`](LOADER-PROBE.md) for the attempt to run the real
`wl82loader.bin`; it needs the WL82 mask-ROM decompressor or a physical unit.

## 6. Tools and prior work

- Virtual-FM-1: https://github.com/jbschooley/Virtual-FM-1
- FM-1+VA: https://baudgirl.com/work/FM-1+VA
- fm1-emu: https://github.com/joakimeriksson/fm1-emu
- AL-255 FM-1-RE: https://github.com/AL-255/FM-1-RE
- benny-sparra FM-1 research: https://github.com/benny-sparra/fm1-dx7-patch-importer
- fm1-backup-restore: https://github.com/workeffortwaste/fm1-backup-restore
  (WL82 loader/BOT protocol and `wl82loader.bin`, SHA-256
  `d41da6126760c9d66660bcc0cac8d27d221806c5e369a8036921efe68dca5376`)

Note on REA: its raw-binary provider supports 6502, x86, x86-64, ARM, ARM64 and
m68k, not JieLi pi32v2. Firmware code was inspected with `fm1-emu --list` (and
Ghidra's pi32v2 plugin is the alternative), not REA.
