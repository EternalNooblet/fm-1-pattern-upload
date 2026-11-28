# FM-1 pattern upload research

Investigating how to get sequencer patterns into an M-VAVE FM-1 while keeping
M-VAVE's official firmware.

The short answer so far:

- **Virtual-FM-1's pattern upload is FM-1+VA-only.** It uses baud girl's
  `F0 43 00 7D 20/21/22` SysEx commands, which stock firmware does not have.
- **Stock V16 has no pattern upload or readback.**
- **Stock V16 does have a MIDI step recorder.** With SEQ open and REC armed,
  each note/chord release advances one pattern step. `fm1-record/` drives that
  recorder from a pattern file.

## What is here

| Path | Contents |
|---|---|
| `fm1-record/` | The stock-compatible recorder tool, tests and usage notes |
| `research/fm1usb.py` | Small helper for the FM-1's packed SysEx experiments |
| `research/README.md` | Findings, evidence and reproduction notes |

## Quick start

Headless test against official V16 in `fm1-emu`:

```sh
cd fm1-record
python3 test_v16_emulator.py --length 16
python3 test_v16_emulator.py --length 64
```

Both tests pass. They verify the notes, chords, velocities and filler rests the
stock recorder wrote into the pattern RAM.

On a physical FM-1, see `fm1-record/README.md`. The short version:

1. SEQ → select pattern → set Steps → REC.
2. `python3 fm1_record.py --port "FM-1" patterns/demo.json`
3. REC to stop, then SAVE → Pattern.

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
