#!/usr/bin/env python3
"""Print the WL82 loader's private-SCSI command table from a decoded loader.

The loader's mask-ROM USB stack hands it a CBW:
    cbw+15  CDB[0]  opcode       0xFD read flash, 0xFB write flash, 0xFC other
    cbw+16  CDB[1]  subcommand
and the loader dispatches at 0x1C04198 on the opcode, then through a `tbh`
jump table on the subcommand. Entry targets are `table_base + 2 * entry`.

Usage: python3 loader_commands.py /tmp/loader.dec.bin
"""
import sys
from pathlib import Path

BASE = 0x1C02000
OPCODES = {0xFD: "READ_FLASH", 0xFB: "WRITE_FLASH", 0xFC: "OTHER_CMD"}
# tbh table address, base for the doubled offsets, subcommand range
TABLES = [
    (0x1C041C0, 0x1C041C0, range(0x00, 0x07), 0xFB),
    (0x1C042C6, 0x1C042C6, range(0x09, 0x17), 0xFC),
    (0x1C0427A, 0x1C0427A, range(0x40, 0x49), 0xFC),
]
# The loader's own error exit.
ERROR = 0x1C04B60


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    code = Path(sys.argv[1]).read_bytes()

    def half(a: int) -> int:
        return int.from_bytes(code[a - BASE : a - BASE + 2], "little")

    # 0xFD has only three subcommands, compared one at a time at 0x1C04242.
    print("opcode FD (READ_FLASH), subcommands 0x05, 0x07, 0x0b")
    for sub, target in ((0x05, 0x1C0437C), (0x07, 0x1C043DE), (0x0B, 0x1C042E2)):
        print(f"  FD:{sub:02X}  -> {target:#010x}")
    print()

    for table, tb, subs, op in TABLES:
        print(f"opcode {op:02X} ({OPCODES[op]}), subcommands {subs.start:#04x}..{subs.stop - 1:#04x}")
        for sub in subs:
            entry = half(table + 2 * (sub - subs.start))
            target = tb + 2 * entry
            print(
                f"  {op:02X}:{sub:02X}  -> {target:#010x}"
                + ("   (rejected)" if target == ERROR else "")
            )
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
