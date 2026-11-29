# fm1-record / fm1-upload

Tools for putting sequencer patterns on a **stock M-VAVE FM-1 running official
V16**, without custom firmware.

There are two independent paths:

| Tool | How | Panel actions | Rests |
|---|---|---|---|
| **`fm1_upload.py`** | Writes the FM-1's own `SEQ64` pattern bank through the JieLi recovery loader | none (plug in, power on; press SEQ afterwards if you want to see it) | true rests |
| `fm1_record.py` | Drives the stock SEQ recorder over MIDI | SEQ, REC, SAVE | filler note only |

`fm1_upload.py` is the full-upload path. It is tested end-to-end offline
against official V16 in `fm1-emu`; the final USB-loader write is implemented
from the tested `fm1-backup-restore` WL82 protocol and still needs its first
run on a physical unit. See [`HARDWARE-TEST.md`](HARDWARE-TEST.md) for the
safe first-run checklist.

There is also a hardware-path proof that needs no FM-1: a strict in-process
WL82 mass-storage device answers INQUIRY, FC0A, FD05, FB01, FB04 and FC0C, and
the real `fm1_upload.py --device` path runs against it unchanged. The bank it
writes is then booted in official V16 and the pattern is checked. See
`test_virtual_loader_upload.py`.

---

## True upload: `fm1_upload.py`

Stock V16 stores the 16 patterns as a 32968-byte `D7Q4` file in the `SEQ64`
flash partition:

```
flash 0x0DA000  SEQ64 partition
      0x0E3000  file header (20 bytes)
      0x0E3014  16 x 64 x 32-byte steps  (32768 bytes, plain)
      0x0EB014  180-byte settings tail
```

The tool reads that file, replaces one pattern (or leaves the others alone),
recomputes both CRC32s, writes the file back, verifies it, and resets into the
normal firmware. An empty step is a real rest; chords and held notes are
plain step bytes.

### Build a pattern

Pattern JSON uses the same format as `fm1_record.py`:

```json
{
  "length": 8,
  "rate": 5,
  "tempo": 120,
  "gate": 80,
  "swing": 50,
  "steps": [
    {"notes": [72], "velocity": 100},
    {"notes": []},
    {"notes": [65, 69], "velocity": 90},
    {"notes": []},
    {"notes": [60], "velocity": 70},
    {"notes": []},
    {"notes": [64], "velocity": 60},
    {"notes": []}
  ]
}
```

A note may be `{"note": 60, "velocity": 100, "length": 4}` to hold it for four
steps. `length` is the pattern loop length, 1..64.

### Offline test (no FM-1)

```sh
python3 test_seq64_emulator.py
```

This builds a bank, patches a flash image, boots official V16 in `fm1-emu`, and
checks the pattern RAM including the true rests.

Patch an existing emulator flash image yourself:

```sh
python3 fm1_upload.py --flash-image base.bin --output patched.bin \
  --pattern 1 patterns/rests.json
```

### Hardware upload

Requirements:

```sh
pip install mido python-rtmidi pyusb
```

On Debian/Ubuntu: `sudo apt install python3-mido python3-rtmidi python3-usb`.
The process needs permission to open the FM-1's USB device (a udev rule or
`sudo`).

First do the safe, read-only check — it only reads the current bank:

```sh
python3 fm1_upload.py --device --dump-bank current-bank.bin
```

Then upload:

```sh
python3 fm1_upload.py --device --pattern 1 patterns/rests.json
```

What happens:

1. The tool sends `F0 22 24 35 7D F7`, the stock firmware's recovery-loader
   command.
2. The FM-1 re-enumerates as a USB mass-storage device. The tool talks to the
   WL82 loader, uploading its RAM loader if the ROM loader asks for it.
3. It reads the current `SEQ64` bank and saves a local backup
   (`fm1-bank-p1-*.bin`).
4. It replaces the selected pattern, recomputes the header CRCs, erases and
   programs only the `SEQ64` sectors, and reads them back to verify.
5. It sends the loader's `RUN_APP` command and the FM-1 returns to the normal
   firmware.

After the reboot, press **SEQ** to see the pattern. No REC or SAVE is needed.
Nothing outside the `SEQ64` pattern bank is written; presets, FX, globals and
the firmware are untouched.

If anything fails mid-write, the device stays in the loader. Power-cycle it and
restore the saved bank with:

```sh
python3 fm1_upload.py --device --restore-bank current-bank.bin
```

The same command works offline with `--flash-image base.bin`.

---

## Recorder fallback: `fm1_record.py`

If you do not want to use the loader at all, the stock recorder still works.
With SEQ open and REC armed, each note/chord release advances one step:

```sh
pip install mido python-rtmidi
python3 fm1_record.py --port "FM-1" patterns/demo.json
```

Then press REC to stop and SAVE → Pattern. This path cannot create true rests;
it uses note 28 at velocity 1 as a filler. The upload path above is better.

---

## Tests

```sh
python3 test_seq64_emulator.py     # pattern file -> patched flash -> V16 boot
python3 test_virtual_loader_upload.py  # full --device path against a virtual WL82 loader
python3 test_loader_protocol.py    # WL82 CDB/CRC/run-app wire format
python3 test_bot_transport.py      # USB BOT CBW/CSW and short transfers
python3 test_v16_emulator.py       # legacy recorder path, 16/64 steps
```

All pass offline. In `test_virtual_loader_upload.py` the real hardware path
issues INQUIRY once, FC0A once, FD05 258 times (read + verify), FB01 9 times
(one per sector), FB04 129 times (one per page), and FC0C once; the resulting
flash boots official V16 with steps `[[72], [], [65, 69], [], [60], [], [64], []]`.

The remaining hardware-only step is the actual USB loader write on a physical
FM-1; `--dump-bank` is the safe first run.

## Files

- `seq64.py` — `SEQ64` pattern bank encoder/decoder and CRC header
- `fm1_upload.py` — true upload / offline patch / bank dump CLI
- `fm1_loader.py` — WL82 USB mass-storage BOT/SCSI loader protocol
- `fm1_record.py` — legacy MIDI-recorder tool
- `patterns/rests.json` — example with true rests
- `patterns/demo.json` — legacy recorder example
