#!/usr/bin/env python3
"""Teach fm1-emu's SPI0 model the DMA window the WL82 RAM loader drives.

The loader's bulk flash transfer (0x1C04C66) does not move bytes through CON/BUF
the way the stock firmware does. It writes

    0x11C0C = RAM buffer address
    0x11C10 = byte count

and then polls CON bit15 for completion. fm1-emu's `spiflash.rs` knows only
0x11C00 (CON) and 0x11C08 (BUF), so without this the loader spins forever in
`1c03876: r1 = [r0+0]; if ((r1 & 0x8000) == 0) goto` and nothing is programmed.

Run from the fm1-emu checkout root:

    python3 apply-spi0-dma.py .

Then, from the same root:

    cargo run --release -q -p fm1-emu --example loader_cmd -- \
        /tmp/loader.run.bin 20000000 --stub-io FB:04:0E3000:0100:A0 FD:05:0E3000:0100
"""
import sys
from pathlib import Path


def patch(path: Path, old: str, new: str) -> None:
    s = path.read_text()
    if new in s:
        print(f"{path}: already patched")
        return
    if old not in s:
        raise SystemExit(f"{path}: expected text not found")
    path.write_text(s.replace(old, new))
    print(f"{path}: patched")


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    flash = root / "crates/fm1-soc/src/spiflash.rs"
    lib = root / "crates/fm1-soc/src/lib.rs"

    patch(
        flash,
        """    /// FM1_FLASH_CUT: the op that is cut half way; none reach the chip after it
    pub cut_at: Option<u32>,
}""",
        """    /// FM1_FLASH_CUT: the op that is cut half way; none reach the chip after it
    pub cut_at: Option<u32>,
    /// SPI0's DMA window: the RAM address a bulk transfer works from or into.
    pub dma_addr: u32,
}""",
    )
    patch(
        flash,
        """            cut_at: std::env::var("FM1_FLASH_CUT").ok().and_then(|v| v.parse().ok()),
        }""",
        """            cut_at: std::env::var("FM1_FLASH_CUT").ok().and_then(|v| v.parse().ok()),
            dma_addr: 0,
        }""",
    )
    patch(
        flash,
        """    /// One byte exchanged on MOSI; returns the byte on MISO.
    fn transfer(&mut self, out: u8) -> u8 {""",
        """    /// One byte exchanged on MOSI; returns the byte on MISO. Public for the SPI0 DMA window,
    /// which the SoC feeds from RAM.
    pub fn xfer(&mut self, out: u8) -> u8 {
        self.transfer(out)
    }

    /// One byte exchanged on MOSI; returns the byte on MISO.
    fn transfer(&mut self, out: u8) -> u8 {""",
    )
    # Reading the flash back: the loader uses 0x3B, fast read, dual output. fm1-emu knows
    # 0x03/0x0B only, so every byte of an FD05 read came back 0xFF. Modelled byte for byte
    # (two dummy bytes, then data), which is what the chip's DMA-side serialiser delivers.
    patch(
        flash,
        "            0x03 | 0x0b | 0x20 | 0xd8 | 0x02 => {",
        "            0x03 | 0x0b | 0x3b | 0x20 | 0xd8 | 0x02 => {",
    )
    patch(
        flash,
        """                } else if self.cmd == 0x0b && k == 3 {
                    0xff // fast-read dummy byte""",
        """                } else if self.cmd == 0x3b && k <= 4 {
                    0xff // fast read, dual output: two dummy bytes before the data
                } else if self.cmd == 0x0b && k == 3 {
                    0xff // fast-read dummy byte""",
    )
    patch(
        flash,
        "                    let off = if self.cmd == 0x0b { k - 4 } else { k - 3 };",
        """                    let off = if self.cmd == 0x3b {
                        k - 5
                    } else if self.cmd == 0x0b {
                        k - 4
                    } else {
                        k - 3
                    };""",
    )
    # Reading a 0x3B command needs the same read branch as 0x03/0x0B.
    patch(
        flash,
        "                } else if self.cmd == 0x03 || self.cmd == 0x0b {",
        "                } else if self.cmd == 0x03 || self.cmd == 0x0b || self.cmd == 0x3b {",
    )
    patch(
        lib,
        """            Region::Spi0 => {
                self.flash.write(addr, value);
                self.sync_xip();
            }""",
        """            Region::Spi0 => {
                match addr {
                    // SPI0's DMA window: the WL82 RAM loader points it at a buffer and a length;
                    // writing the length moves the bytes, CON bit12 choosing the direction
                    // (1 = into RAM, 0 = out).
                    0x11c0c => self.flash.dma_addr = value,
                    0x11c10 => {
                        let n = (value as usize).min(1 << 20);
                        let base = self.flash.dma_addr.wrapping_sub(RAM_BASE);
                        let rx = self.flash.con & 0x1000 != 0;
                        for i in 0..n as u32 {
                            let o = base.wrapping_add(i);
                            if (o as usize) >= self.ram.len() {
                                break;
                            }
                            if rx {
                                let b = self.flash.xfer(0xff);
                                self.ram.write8(o, b);
                            } else {
                                let b = self.ram.read8(o);
                                self.flash.xfer(b);
                            }
                        }
                        self.flash.con |= 0x8000;
                    }
                    _ => self.flash.write(addr, value),
                }
                self.sync_xip();
            }""",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
