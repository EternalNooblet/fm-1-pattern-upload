# First hardware run

The offline path is verified in `fm1-emu`. The remaining step is the real
USB-loader write. Do these in order.

## 0. What you need

- FM-1 on official V16, USB cable, powered on.
- `pip install mido python-rtmidi pyusb`
- Permission to open the FM-1's USB device. On Linux, either run as root for
  the first test or install a udev rule for the FM-1. The loader may appear as
  a USB mass-storage device; do not mount it.

## 1. Find the MIDI port

```sh
python3 fm1_record.py --list-ports
```

If the FM-1 port is not named like `FM-1`, note its name and pass `--port`.

## 2. Safe read-only loader test

This does not write flash. It proves the reboot/loader/USB path works:

```sh
python3 fm1_upload.py --device --dump-bank current-bank.bin
```

Expected:

- the FM-1 restarts into the loader,
- the tool prints `read 32968 bytes to current-bank.bin`,
- the FM-1 resets back into the normal firmware.

If it fails, capture:

- the exact error,
- the loader's USB VID:PID (Linux `lsusb`, macOS System Information › USB),
- the INQUIRY product string if shown.

The loader code accepts `4c4a:c755`, `4d4a:4155`, `1209:0001`, `3654:7756`
and `4353:b64b`. A new revision with another ID needs that list extended.

## 3. Upload a test pattern

```sh
python3 fm1_upload.py --device --pattern 1 patterns/rests.json
```

Expected:

- the tool backs up the current bank to `fm1-bank-p1-*.bin`,
- writes and verifies 32968 bytes,
- the FM-1 resets into the normal firmware,
- press **SEQ**: pattern 1 shows steps 1/3/5/7 filled and Steps 8.

No REC or SAVE is used.

## 4. If the write is interrupted

The FM-1 stays in the loader. Power-cycle it, then restore the backup:

```sh
python3 fm1_upload.py --device --restore-bank current-bank.bin
```

Only the `SEQ64` pattern bank is written; presets, FX, globals, the app and the
bootloader are not touched.

## 5. What to report back

- Does `--dump-bank` succeed?
- Does the upload + reboot work?
- On the SEQ screen, are the expected steps filled?
- Any loader VID:PID or INQUIRY product string that differed.
