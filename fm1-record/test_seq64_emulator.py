#!/usr/bin/env python3
"""End-to-end offline test: build a SEQ64 bank, patch a flash image, boot it.

This proves the upload payload and the exact flash layout without the USB
loader: the patched image is booted in fm1-emu and the pattern RAM is checked.
"""

from __future__ import annotations

import json
import os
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
STEP = 32


def boot(flash: Path, keys: str, ram: Path, ms: int = 3000) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["FM1_NO_PLAY"] = "1"
    env["FM1_BENCH_KEYS"] = keys
    env["FM1_DUMPRAM"] = str(ram)
    cmd = [str(FM1_LIVE), "--fwsc", str(V16), "--shot", str(ms), "--lcd-only",
           "--flash", str(flash)]
    return subprocess.run(cmd, cwd=str(FM1_LIVE.parent), env=env,
                          capture_output=True, text=True, timeout=180)


def steps_from_ram(path: Path, count: int) -> list[list[int]]:
    data = path.read_bytes()
    base = PATTERN_RAM - 0x01C00000
    out = []
    for k in range(count):
        s = data[base + k * STEP:base + (k + 1) * STEP]
        n = min(s[30], 9)
        out.append(list(s[0:n]))
    return out


def main() -> int:
    if not FM1_LIVE.exists():
        sys.exit(f"fm1-live not found: {FM1_LIVE}")
    if not V16.exists():
        sys.exit(f"official V16 package not found: {V16}")
    pattern_json = HERE / "patterns" / "rests.json"
    data = json.loads(pattern_json.read_text())

    with tempfile.TemporaryDirectory(prefix="fm1-seq64-") as td:
        td = Path(td)
        base = td / "base.bin"
        patched = td / "patched.bin"
        ram1 = td / "ram1.bin"
        ram2 = td / "ram2.bin"

        # A fresh boot enters SEQ once, which makes the firmware write a valid
        # empty SEQ64 bank into the flash image.
        p = boot(base, "1200:SEQ,1350:SEQ^", ram1)
        if p.returncode != 0:
            print(p.stdout[-2000:], p.stderr[-2000:], file=sys.stderr)
            sys.exit("base boot failed")

        p = subprocess.run(
            [sys.executable, str(HERE / "fm1_upload.py"),
             "--flash-image", str(base), "--output", str(patched),
             "--pattern", "1", str(pattern_json)],
            cwd=str(HERE), capture_output=True, text=True, timeout=60)
        print(p.stdout.strip())
        if p.returncode != 0:
            print(p.stderr[-2000:], file=sys.stderr)
            sys.exit("offline upload failed")

        p = boot(patched, "1200:SEQ,1350:SEQ^", ram2)
        if p.returncode != 0:
            print(p.stdout[-2000:], p.stderr[-2000:], file=sys.stderr)
            sys.exit("patched boot failed")

        got = steps_from_ram(ram2, len(data["steps"]))
        ok = True
        print("\nstep  expected              booted pattern")
        for i, (raw, notes) in enumerate(zip(data["steps"], got), 1):
            expected = [n if isinstance(n, int) else n["note"] for n in raw.get("notes", [])]
            same = expected == notes
            ok &= same
            print(f"{i:4}  {str(expected):<21} {str(notes):<21} {'OK' if same else 'MISMATCH'}")

        print("\nRESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
