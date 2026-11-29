#!/usr/bin/env python3
"""Decode a JieLi WL82 loader blob and disassemble it with JieLi's own toolchain.

The loader ships enciphered with the MengLi stream cipher, but the stream is
restarted every 512 bytes -- the loader's own startup code sets `r1 = 512` and
calls the block routine. A single continuous cipher pass over the whole file
produces garbage after the first block; decoding block-by-block produces code
that JieLi's pi32v2 objdump disassembles cleanly and real strings ("Hello wl82
Loader", "run loader ok", "ERROR: invalid offset(0x%x) or data length(0x%x)").

Usage:
    python3 decode_loader.py wl82loader.bin /tmp/loader.dec.bin [/tmp/loader.disasm] [--stub-rom]

`--stub-rom` also nops the loader's single call into mask ROM (the `call
0x1E00428` at 0x1C0278E), so the image can be run in an emulator that has no
mask ROM. It changes nothing else.

The disassembly needs the vendor toolchain:
    https://pkgman.jieliapp.com/s/linux-toolchain
    jieli-linux-toolchains-*/common/bin/objdump
"""
import subprocess
import sys
from pathlib import Path

BLOCK = 512
MAGIC = "孟黎我爱你，玉林".encode("gb2312")


def crc16(data: bytes, crc: int = 0) -> int:
    for val in data:
        crc ^= (val & 0xFF) << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def decode_block(block: bytes) -> bytes:
    key = 0xFFFFFFFF
    crc = crc16((key >> 16).to_bytes(2, "little"), key & 0xFFFF)
    out = bytearray(block)
    for i in range(len(out)):
        crc = crc16(MAGIC[i % 16 : i % 16 + 1], crc)
        out[i] ^= crc & 0xFF
    return bytes(out)


def decode(blob: bytes) -> bytes:
    out = bytearray()
    for off in range(0, len(blob), BLOCK):
        out += decode_block(blob[off : off + BLOCK])
    return bytes(out)


# The only call in the image that leaves it: `call 0x1E00428`, mask-ROM code.
ROM_CALL = 0x1C0278E


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    stub = "--stub-rom" in sys.argv
    if len(args) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    src, dst = Path(args[0]), Path(args[1])
    blob = src.read_bytes()
    code = bytearray(decode(blob))
    print(f"{src} {len(blob)} bytes -> {dst}")
    if stub:
        off = ROM_CALL - 0x1C02000
        assert code[off : off + 4] == bytes([0x8F, 0xEA, 0x4B, 0xEE]), code[off : off + 4].hex()
        code[off : off + 4] = b"\x00\x00\x00\x00"
        print(f"stubbed mask-ROM call at {ROM_CALL:#x}")
    dst.write_bytes(code)

    if len(args) > 2:
        asm = Path("/tmp/loader_incbin.S")
        obj = Path("/tmp/loader_incbin.o")
        elf = Path("/tmp/loader.elf")
        asm.write_text(
            '.section .text,"ax"\n.globl _start\n_start:\n'
            f'.incbin "{dst.resolve()}"\n'
        )
        tool = Path(__file__).resolve().parent / "toolchain"
        tc = next(tool.glob("jieli-linux-toolchains-*"), None)
        if tc is None:
            print("no vendor toolchain under research/toolchain/", file=sys.stderr)
            return 1
        subprocess.run([str(tc / "pi32v2/bin/clang"), "-target", "pi32v2", "-c", str(asm), "-o", str(obj)], check=True)
        subprocess.run([str(tc / "pi32v2/bin/ld"), "-Ttext=0x1C02000", "-e", "_start", str(obj), "-o", str(elf)], check=True)
        disasm = subprocess.run([str(tc / "common/bin/objdump"), "-d", str(elf)], check=True, capture_output=True, text=True).stdout
        Path(args[2]).write_text(disasm)
        print(f"disassembly -> {args[2]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
