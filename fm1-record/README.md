# fm1-record

Author patterns on a **stock M-VAVE FM-1 running official V16** by driving its
own step recorder over MIDI.

This exists because stock V16 has **no SysEx pattern upload**. The
Virtual-FM-1 pattern sync (`F0 43 00 7D 20/21/22`) belongs to baud girl's
FM-1+VA firmware. Stock V16 only accepts DX7 voice/bank data, channel MIDI,
a few vendor commands, and its own panel/recorder actions.

The FM-1's recorder does accept MIDI notes while SEQ is open and REC is armed:
each note or chord release advances one step. This tool sends exactly those
messages.

## Status

- Tested end-to-end against **official V16 (`FM-1_016`)** in `fm1-emu`,
  at 16 and 64 steps.
- The MIDI transport was checked against an ALSA `Midi Through` loopback.
- Not yet run on a physical unit.
- The emulator test verifies the pattern RAM the stock recorder wrote.

## What it can and cannot do

Can:

- record up to 64 steps
- record chords (the V16 step layout has nine note slots; tested with two)
- set per-note velocity
- work with any Voice/pattern selected on the FM-1
- run over any MIDI port (USB-MIDI, DIN, etc.)

Cannot:

- upload a pattern without pressing REC/SAVE on the panel
- create a true rest (see below)
- set pattern length, rate, tempo, gate or swing over MIDI
- read the pattern back from the device

### The rest problem

Stock V16 has no “rest” MIDI message. I measured these on official V16:

- `Note On` with velocity 0: ignored, no step
- bare `Note Off`: ignored, no step
- CC 120/123/64: no step
- notes below MIDI 28: rejected by the recorder

So an empty step is represented by a **filler note**. The default is MIDI 28
with velocity 1. It is quiet (about −25 dB versus velocity 100 on the test
patch) but **not silent**. If that is not acceptable, use `--no-rests` and
insert rests manually with the panel's step editor, or clear the filler steps
the tool prints after a send.

This is the main hardware-validation item: check how audible the filler note
is on your unit/patch, and whether a better filler note or a panel-side rest
workflow is preferable.

## Pattern format

```json
{
  "name": "demo",
  "length": 16,
  "channel": 1,
  "steps": [
    {"notes": [60], "velocity": 100},
    {"notes": []},
    {"notes": [64, 67], "velocity": 90},
    {"notes": [{"note": 67, "velocity": 80}]}
  ]
}
```

- `length` pads with empty steps (1..64).
- `channel` is 1-based (default 1; the FM-1's default is All/Omni).
- `notes` may be integers or `{note, velocity}` objects.
- `rest: false` on an empty step skips it instead of recording a filler.
- Per-pattern overrides: `rest_note`, `rest_velocity`.

## Hardware use

Install the MIDI dependency:

```sh
pip install mido python-rtmidi
```

On Debian/Ubuntu, `sudo apt install python3-mido python3-rtmidi` also works.
The `--emit-fm1-script` path is standard-library only.

List ports:

```sh
python3 fm1_record.py --list-ports
```

On the FM-1:

1. Press **SEQ** and select the pattern.
2. Set **Steps** with K4, and Rate/Tempo/Gate/Swing as wanted.
3. Press **REC**.
4. Run:

```sh
python3 fm1_record.py --port "FM-1" patterns/demo.json
```

5. Press **REC** to stop.
6. Press **SAVE** and choose **Pattern**.

The tool waits 3 seconds by default before sending (`--delay`).

## Headless test with official V16

This is the test that was run here:

```sh
python3 test_v16_emulator.py
python3 test_v16_emulator.py --length 64
```

It:

1. builds a 16-step pattern (notes, chords and filler rests)
2. emits the same MIDI messages the real tool sends as an `FM1_BENCH_KEYS` script
3. presses SEQ, sets Steps to 16 with K4, arms REC
4. runs `fm1-live --shot 6000 --lcd-only` with the official `FM-1.fwsc`
5. dumps RAM and checks the recorded steps at `0x01C1F1B8` (32 bytes/step)

Expected result:

```
RESULT: PASS
```

Paths can be overridden:

```sh
FM1_LIVE=/path/to/fm1-live FM1_V16=/path/to/FM-1.fwsc python3 test_v16_emulator.py
```

To produce the script by hand:

```sh
python3 fm1_record.py --emit-fm1-script --arm patterns/demo.json > keys.txt
FM1_BENCH_KEYS=@keys.txt FM1_DUMPRAM=ram.bin \
  fm1-live --fwsc FM-1.fwsc --shot 6000 --lcd-only
```

## V16 step layout observed in the emulator

Current pattern buffer: `0x01C1F1B8`, 32 bytes per step.

```
+0..8   notes (0xFF = empty)
+10     rate / note value
+11..   note-end list
+20..28 velocities
+30     note count
+31     end count / flags
```

This is close to the FM-1+VA `Fm1Seq` step layout, so much of
`Virtual-FM-1/firmwares/fm1_common/Fm1Seq.cpp` could be reused if a stock write
path is ever found.

## Next steps

- Validate on hardware: filler-note audibility, 64-step recording, SAVE.
- Investigate the V16 `00 59` object-4 settings block for setting pattern
  length/tempo/gate/swing without the panel.
- Keep looking for a save trigger or a hidden pattern-write command; none was
  found in the V16 vendor object table (only settings, banks and text).
