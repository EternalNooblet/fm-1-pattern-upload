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

## 3. What stock V16 does support: MIDI recording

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

Current-pattern RAM in the emulator:

```
0x01C1F1B8, 32 bytes per step (up to 64 steps)
+0..8   notes (0xFF = empty)
+10     rate / note value
+11..   note-end list
+20..28 velocities
+30     note count
+31     end count / flags
```

A watchpoint showed the recorder writing at PC `0x02010D84`.

## 4. Rest limitation

There is no working rest message. The tool uses MIDI note 28 at velocity 1 as a
filler. It is quiet but not silent (about −25 dB versus velocity 100 on the
test patch). True rests currently require clearing the filler steps on the
panel or using `--no-rests` and adding rests manually.

## 5. Reproducing

Download:

- official V16 `FM-1.fwsc` from M-VAVE
- `fm1-live` / `fm1-emu` from https://github.com/joakimeriksson/fm1-emu

Run:

```sh
cd fm1-record
FM1_V16=/path/to/FM-1.fwsc FM1_LIVE=/path/to/fm1-live \
  python3 test_v16_emulator.py --length 16
FM1_V16=/path/to/FM-1.fwsc FM1_LIVE=/path/to/fm1-live \
  python3 test_v16_emulator.py --length 64
```

## 6. Tools and prior work

- Virtual-FM-1: https://github.com/jbschooley/Virtual-FM-1
- FM-1+VA: https://baudgirl.com/work/FM-1+VA
- fm1-emu: https://github.com/joakimeriksson/fm1-emu
- AL-255 FM-1-RE: https://github.com/AL-255/FM-1-RE
- benny-sparra FM-1 research: https://github.com/benny-sparra/fm1-dx7-patch-importer

Note on REA: its raw-binary provider supports 6502, x86, x86-64, ARM, ARM64 and
m68k, not JieLi pi32v2. Firmware code was inspected with `fm1-emu --list` (and
Ghidra's pi32v2 plugin is the alternative), not REA.
