#!/usr/bin/env python3
"""fm1_record - author patterns on a stock M-VAVE FM-1 (V16) over MIDI.

The stock FM-1 has no SysEx pattern upload. What it does have is its own
step recorder: with SEQ open and REC armed, each incoming note/chord release
advances the pattern one step. This tool drives that recorder.

Workflow on the FM-1:
  1. Press SEQ and select the pattern.
  2. Set Steps (K4) and, if wanted, Rate/Tempo/Gate/Swing.
  3. Press REC.
  4. Run this tool.
  5. Press REC to stop, then SAVE -> Pattern.

Limitations of the stock recorder (measured on official V16):
  - There is no rest message. A "rest" here is a filler note (default MIDI 28,
    velocity 1). It is quiet but not silent. Set `"rest": false` in a step, or
    use --no-rests, to skip rests instead (the following notes then move up).
  - Notes below MIDI 28 are rejected by the recorder.
  - Velocity 0 is not a rest; it is ignored.
  - REC and SAVE remain panel actions.

Pattern JSON:
  {
    "name": "demo",
    "steps": [
      {"notes": [60], "velocity": 100},
      {"notes": []},
      {"notes": [64, 67], "velocity": 90}
    ]
  }

A note may also be {"note": 60, "velocity": 80}. `"rest": false` on an empty
step skips it. Steps can be padded with `"length": 64`.

Real MIDI output needs mido + python-rtmidi:
  pip install mido python-rtmidi
  python3 fm1_record.py --list-ports
  python3 fm1_record.py --port "FM-1" pattern.json

Headless emulator test:
  python3 fm1_record.py --emit-fm1-script --arm pattern.json > keys.txt
  FM1_BENCH_KEYS=@keys.txt FM1_DUMPRAM=ram.bin fm1-live ... --shot 4000 --lcd-only

This file is deliberately dependency-free for the script output path.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from typing import Iterable, Iterator


# --------------------------------------------------------------------------- model


@dataclass
class Note:
    note: int
    velocity: int = 100


@dataclass
class Step:
    notes: list[Note] = field(default_factory=list)
    rest: bool = True          # for an empty step, send the filler note
    velocity: int = 100


@dataclass
class Pattern:
    name: str = "pattern"
    steps: list[Step] = field(default_factory=list)
    channel: int = 1           # 1-based MIDI channel
    rest_note: int = 28        # lowest note the stock recorder accepts in practice
    rest_velocity: int = 1

    @staticmethod
    def load(path: str) -> "Pattern":
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return Pattern.from_dict(data)

    @staticmethod
    def from_dict(data: dict) -> "Pattern":
        p = Pattern(
            name=str(data.get("name", "pattern")),
            channel=int(data.get("channel", 1)),
            rest_note=int(data.get("rest_note", 28)),
            rest_velocity=int(data.get("rest_velocity", 1)),
        )
        for raw in data.get("steps", []):
            st = Step(velocity=int(raw.get("velocity", 100)))
            st.rest = bool(raw.get("rest", True))
            for n in raw.get("notes", []):
                if isinstance(n, int):
                    st.notes.append(Note(n, st.velocity))
                else:
                    st.notes.append(Note(int(n["note"]), int(n.get("velocity", st.velocity))))
            p.steps.append(st)
        length = data.get("length")
        if length is not None:
            length = int(length)
            if length < 1 or length > 64:
                raise ValueError("length must be 1..64")
            if len(p.steps) > length:
                p.steps = p.steps[:length]
            while len(p.steps) < length:
                p.steps.append(Step())
        return p

    def validate(self) -> None:
        if not 1 <= self.channel <= 16:
            raise ValueError("channel must be 1..16")
        if not self.steps:
            raise ValueError("pattern has no steps")
        if len(self.steps) > 64:
            raise ValueError("the FM-1 has at most 64 steps per pattern")
        if not 1 <= self.rest_velocity <= 127:
            raise ValueError("rest_velocity must be 1..127")
        if not 0 <= self.rest_note <= 127:
            raise ValueError("rest_note must be 0..127")
        if any(not st.notes and st.rest for st in self.steps) and self.rest_note < 28:
            raise ValueError(
                "rest_note below 28 is rejected by the stock V16 recorder; use 28 or higher"
            )
        for i, st in enumerate(self.steps, 1):
            if len(st.notes) > 9:
                raise ValueError(f"step {i}: at most 9 notes per step")
            for n in st.notes:
                if not 0 <= n.note <= 127:
                    raise ValueError(f"step {i}: note out of range: {n.note}")
                if not 1 <= n.velocity <= 127:
                    raise ValueError(f"step {i}: velocity must be 1..127 (velocity 0 is ignored by the FM-1)")
                if n.note < 28:
                    raise ValueError(
                        f"step {i}: note {n.note} is below 28, which the stock V16 recorder rejects"
                    )

    def expected_recording(self) -> list[tuple[list[int], int]]:
        """The (notes, velocity) the recorder should hold for each step."""
        out = []
        for st in self.steps:
            if st.notes:
                out.append(([n.note for n in st.notes], st.notes[0].velocity))
            elif st.rest:
                out.append(([self.rest_note], self.rest_velocity))
            else:
                out.append(([], 0))
        return out


# ------------------------------------------------------------------------- MIDI


def status(kind: str, channel: int) -> int:
    base = {"note_off": 0x80, "note_on": 0x90}[kind]
    return base | ((channel - 1) & 0x0F)


def step_messages(pattern: Pattern, step: Step, gap_ms: int) -> Iterator[tuple[int, bytes]]:
    """Yield (offset_ms, raw MIDI) for one recorder step.

    A chord is sent as all note-ons, a short gap, then all note-offs. The
    recorder advances when the last held note is released.
    """
    on = status("note_on", pattern.channel)
    off = status("note_off", pattern.channel)
    if step.notes:
        notes = step.notes
    elif step.rest:
        notes = [Note(pattern.rest_note, pattern.rest_velocity)]
    else:
        return
    for n in notes:
        yield 0, bytes([on, n.note, n.velocity])
    yield gap_ms, b""  # marker: wait for the note-ons to register
    for n in notes:
        yield 0, bytes([off, n.note, 0])


def pattern_events(pattern: Pattern, note_gap_ms: int = 80, step_gap_ms: int = 40) -> list[tuple[int, bytes]]:
    """A flat list of (offset_ms, midi_bytes) from the first event."""
    pattern.validate()
    out: list[tuple[int, bytes]] = []
    now = 0
    for st in pattern.steps:
        last = 0
        for offset, msg in step_messages(pattern, st, note_gap_ms):
            now += offset
            if msg:
                out.append((now, msg))
            last = now
        now = last + step_gap_ms
    return out


def rest_steps(pattern: Pattern) -> list[int]:
    """1-based steps that will hold a filler note instead of true silence."""
    return [i for i, st in enumerate(pattern.steps, 1) if not st.notes and st.rest]


def send_mido(pattern: Pattern, port_name: str | None, delay_s: float) -> None:
    try:
        import mido  # type: ignore
    except ImportError:
        sys.exit(
            "mido is not installed. Install it with:\n"
            "  pip install mido python-rtmidi\n"
            "or use --emit-fm1-script for the headless test."
        )

    names = mido.get_output_names()
    if not names:
        sys.exit("no MIDI outputs found")
    if port_name:
        matches = [n for n in names if port_name.lower() in n.lower()]
        if not matches:
            sys.exit(f"no MIDI output matches {port_name!r}; available:\n  " + "\n  ".join(names))
        port_name = matches[0]
    else:
        port_name = names[0]

    events = pattern_events(pattern)
    total_ms = events[-1][0] if events else 0
    print(f"pattern: {pattern.name}, {len(pattern.steps)} steps, {len(events)} MIDI messages")
    print(f"output:  {port_name}")
    print("on the FM-1: SEQ -> select pattern -> set Steps -> REC")
    if delay_s > 0:
        print(f"starting in {delay_s:.1f}s ...")
        time.sleep(delay_s)

    t0 = time.monotonic()
    with mido.open_output(port_name) as out:
        for at, raw in events:
            wait = t0 + at / 1000.0 - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            out.send(mido.Message.from_bytes(list(raw)))
    print(f"sent {len(events)} messages in {total_ms/1000:.2f}s")
    rests = rest_steps(pattern)
    if rests:
        print("filler steps: " + ", ".join(map(str, rests)))
        print("  (they hold note %d at velocity %d; clear them on the FM-1 for true silence)" %
              (pattern.rest_note, pattern.rest_velocity))
    print("now press REC to stop, then SAVE -> Pattern")


# --------------------------------------------------------------- emulator script


def emit_fm1_script(
    pattern: Pattern,
    arm: bool,
    start_ms: int,
    note_gap_ms: int,
    step_gap_ms: int,
    steps: int | None,
) -> str:
    """Emit an FM1_BENCH_KEYS script for headless fm1-live.

    The stock panel is driven with SEQ/REC and the K4 encoder. The MIDI bytes
    are exactly what the real tool sends.
    """
    items: list[str] = []
    if arm:
        items += [f"{start_ms-700}:SEQ", f"{start_ms-550}:SEQ^"]
        # K4 is encoder 5; the default is 8 steps. Only turn it when the
        # requested length differs.
        length = steps if steps is not None else len(pattern.steps)
        delta = length - 8
        if delta:
            items.append(f"{start_ms-400}:e5:{delta:+d}")
        items += [f"{start_ms-200}:REC", f"{start_ms-50}:REC^"]

    base = start_ms
    events = pattern_events(pattern, note_gap_ms, step_gap_ms)
    for at, raw in events:
        items.append(f"{base + at}:m{raw.hex()}")

    end = base + (events[-1][0] if events else 0)
    if arm:
        items += [f"{end + 300}:REC", f"{end + 450}:REC^"]

    # The emulator sorts by time; duplicate timestamps are fine.
    return ",".join(items)


# ------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pattern", nargs="?", help="pattern JSON file")
    ap.add_argument("--list-ports", action="store_true", help="list MIDI outputs and exit")
    ap.add_argument("--port", help="MIDI output name (substring match); default: first")
    ap.add_argument("--delay", type=float, default=3.0, help="seconds before sending (default 3)")
    ap.add_argument("--channel", type=int, help="override MIDI channel 1..16")
    ap.add_argument("--note-gap-ms", type=int, default=80, help="gap between a chord's note-ons and note-offs (80 ms is the documented hardware floor)")
    ap.add_argument("--step-gap-ms", type=int, default=40, help="gap between recorder steps")
    ap.add_argument("--rest-note", type=int, help="filler note for rests (default 28)")
    ap.add_argument("--rest-velocity", type=int, help="filler velocity for rests (default 1)")
    ap.add_argument("--no-rests", action="store_true", help="skip empty steps instead of using a filler note")
    ap.add_argument("--emit-fm1-script", action="store_true", help="print an FM1_BENCH_KEYS script")
    ap.add_argument("--arm", action="store_true", help="with --emit-fm1-script: press SEQ/REC and set Steps")
    ap.add_argument("--start-ms", type=int, default=1900, help="with --arm: first event time in ms")
    ap.add_argument("--steps", type=int, help="with --arm: pattern length to set on K4")
    args = ap.parse_args(argv)

    if args.list_ports:
        try:
            import mido  # type: ignore
        except ImportError:
            sys.exit("mido is not installed: pip install mido python-rtmidi")
        for n in mido.get_output_names():
            print(n)
        return 0

    if not args.pattern:
        ap.error("pattern JSON file is required (or --list-ports)")

    pattern = Pattern.load(args.pattern)
    if args.channel is not None:
        pattern.channel = args.channel
    if args.rest_note is not None:
        pattern.rest_note = args.rest_note
    if args.rest_velocity is not None:
        pattern.rest_velocity = args.rest_velocity
    if args.no_rests:
        for st in pattern.steps:
            if not st.notes:
                st.rest = False

    if args.emit_fm1_script:
        print(emit_fm1_script(pattern, args.arm, args.start_ms, args.note_gap_ms, args.step_gap_ms, args.steps))
        return 0

    send_mido(pattern, args.port, args.delay)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
