#!/usr/bin/env python3
"""Headless end-to-end test: fm1_record -> official FM-1 V16 in fm1-emu.

It builds a pattern, converts it to the same MIDI messages the real tool sends,
feeds them to the emulator's panel/MIDI script, and verifies the pattern RAM
the stock recorder wrote.

Run:
  python3 test_v16_emulator.py
"""

from __future__ import annotations

import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FM1_LIVE = Path(os.environ.get(
    "FM1_LIVE", ROOT / "emu-bin/fm1-emu-0.5.1-linux-x86_64/fm1-live"))
V16 = Path(os.environ.get("FM1_V16", ROOT / "research/FM-1-V16.fwsc"))
PATTERN_RAM = 0x01C1F1B8
STEP_BYTES = 32

sys.path.insert(0, str(HERE))
import fm1_record  # noqa: E402


def make_pattern(length: int = 16) -> fm1_record.Pattern:
    if length == 16:
        data = {
            "name": "v16-headless-test",
            "length": 16,
            "steps": [
                {"notes": [60], "velocity": 100},
                {"notes": []},
                {"notes": [64, 67], "velocity": 90},
                {"notes": []},
                {"notes": [67], "velocity": 100},
                {"notes": []},
                {"notes": [72], "velocity": 110},
                {"notes": []},
                {"notes": [60], "velocity": 80},
                {"notes": []},
                {"notes": [64, 67], "velocity": 70},
                {"notes": []},
                {"notes": [67], "velocity": 60},
                {"notes": []},
                {"notes": [72], "velocity": 50},
                {"notes": []},
            ],
        }
    elif length == 64:
        steps = [{"notes": []} for _ in range(64)]
        steps[0] = {"notes": [60], "velocity": 100}
        steps[31] = {"notes": [72], "velocity": 90}
        steps[63] = {"notes": [67], "velocity": 80}
        data = {"name": "v16-headless-64", "length": 64, "steps": steps}
    else:
        raise ValueError("this test supports length 16 or 64")
    return fm1_record.Pattern.from_dict(data)


def read_steps(path: Path, count: int) -> list[tuple[list[int], list[int]]]:
    data = path.read_bytes()
    out = []
    for k in range(count):
        base = PATTERN_RAM - 0x01C00000 + k * STEP_BYTES
        step = data[base:base + STEP_BYTES]
        n = min(step[30], 9)
        out.append((list(step[0:n]), list(step[20:20 + n])))
    return out


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--length", type=int, default=16, choices=[16, 64],
                    help="pattern length to test (16 or 64; default 16)")
    args = ap.parse_args()

    if not FM1_LIVE.exists():
        sys.exit(f"fm1-live not found: {FM1_LIVE}")
    if not V16.exists():
        sys.exit(f"official V16 package not found: {V16}")

    pattern = make_pattern(args.length)
    pattern.validate()
    script = fm1_record.emit_fm1_script(
        pattern, arm=True, start_ms=1900, note_gap_ms=80, step_gap_ms=40,
        steps=args.length)
    shot_ms = 6000 if args.length == 16 else 13000

    with tempfile.TemporaryDirectory(prefix="fm1-record-test-") as td:
        keys = Path(td) / "keys.txt"
        ram = Path(td) / "ram.bin"
        keys.write_text(script + "\n", encoding="utf-8")

        env = os.environ.copy()
        env["FM1_NO_PLAY"] = "1"
        env["FM1_BENCH_KEYS"] = f"@{keys}"
        env["FM1_DUMPRAM"] = str(ram)
        cmd = [str(FM1_LIVE), "--fwsc", str(V16), "--shot", str(shot_ms), "--lcd-only"]
        print("running:", " ".join(cmd))
        proc = subprocess.run(cmd, cwd=str(FM1_LIVE.parent), env=env,
                              text=True, capture_output=True, timeout=180)
        if proc.returncode != 0:
            print(proc.stdout[-4000:])
            print(proc.stderr[-4000:], file=sys.stderr)
            sys.exit(f"fm1-live exited {proc.returncode}")

        if not ram.exists():
            sys.exit("no RAM dump produced")

        got = read_steps(ram, len(pattern.steps))
        expected = pattern.expected_recording()

        ok = True
        print("\nstep  expected                         recorded")
        print("----  -------------------------------  -------------------------------")
        for i, ((en, ev), (gn, gv)) in enumerate(zip(expected, got), 1):
            e = f"{en} vel {ev}" if en else "(skipped)"
            g = f"{gn} vel {gv[0] if len(set(gv)) == 1 else gv}" if gn else "(empty)"
            same = (set(en) == set(gn)) and (all(v == ev for v in gv) if en else not gn)
            ok &= same
            print(f"{i:4}  {e:<33}  {g:<33}  {'OK' if same else 'MISMATCH'}")

        # The recorder must not leave old notes past the pattern length.
        tail = read_steps(ram, 64)[len(pattern.steps):]
        if any(notes for notes, _ in tail):
            ok = False
            print("\nMISMATCH: notes remain past step", len(pattern.steps))

        print("\nRESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
