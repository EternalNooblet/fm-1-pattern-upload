//! Drive the real WL82 loader's SCSI private-command handler and record what it does.
//!
//! The loader registers a callback at 0x1C03E4A, entered as
//!     handler(cbw: *const u8, resp: *mut u8)
//! It reads the SCSI opcode at cbw+15 (CDB[0]) and the subcommand at cbw+16
//! (CDB[1]) and dispatches at 0x1C04198. For each (opcode, subcommand) on the
//! command line this starts a fresh machine on the real loader image, calls
//! that exact entry point with a real CBW, and records which handler branch
//! the loader took and what it wrote back.
use fm1_core::Bus;
use fm1_soc::machine::{Machine, Options};

const HANDLER: u32 = 0x1C03E4A;
const CBW: u32 = 0x1C0D000;
const RESP: u32 = 0x1C0D200;
const SP0: u32 = 0x1C0D404;
const EPILOGUE: u32 = 0x1C04B64;

/// Handler bodies, from the loader's own jump tables.
const BRANCHES: &[(u32, &str)] = &[
    (0x1C041CE, "FB00-header"),
    (0x1C04458, "FB01"),
    (0x1C0448E, "FB02"),
    (0x1C044BE, "FB04"),
    (0x1C045AA, "FB06"),
    (0x1C0437C, "FD05"),
    (0x1C043DE, "FD07"),
    (0x1C042E2, "FC0B"),
    (0x1C042EE, "FC09"),
    (0x1C0462C, "FC0A"),
    (0x1C046FE, "FC13"),
    (0x1C0477C, "FC0C"),
    (0x1C047EA, "FC0E"),
    (0x1C04874, "FC14"),
    (0x1C0466C, "FC12"),
    (0x1C04886, "FC16"),
    (0x1C04B60, "rejected"),
    (0x1C043AC, "FD05-read-loop"),
    (0x1C044FE, "FB04-write-loop"),
    (0x1C041CE, "FB00"),
];

fn machine(blob: &[u8], init: u32) -> Machine {
    let base = 0x1C02000u32;
    let mut o = Options::default();
    o.user = false;
    let mut m = Machine::from_image(vec![0u8; 1 << 20], base, &o);
    for (i, b) in blob.iter().enumerate() {
        m.soc.write8(base + i as u32, *b);
    }
    m.cpu.pc = base;
    m.cpu.sp = 0x1C138D0;
    m.cpu.ssp = 0x1C148D0;
    m.cpu.regs[0] = 0x1C0E000;
    for i in 0..0x40 {
        m.soc.write8(0x1C0E000 + i, 0);
    }
    m.soc.usb.plug(240_000_000);
    if init > 0 {
        // Run the loader's own init, but stop the moment its entry returns
        // (pc leaves the loader image) instead of walking off into memory.
        let mut done = 0u32;
        while done < init && m.cpu.pc >= 0x1C02000 {
            if m.run(1000).is_err() {
                break;
            }
            done += 1000;
        }
    }
    m
}

fn main() {
    let path = std::env::args().nth(1).expect("usage: loader_cmd IMAGE [INIT_STEPS] OP:SUB ...");
    let init: u32 = std::env::args().nth(2).and_then(|s| s.parse().ok()).unwrap_or(400_000);
    let blob = std::fs::read(&path).expect("read loader");
    eprintln!("image {} bytes at {:#x}; init {} steps per call", blob.len(), 0x1C02000u32, init);

    for arg in std::env::args().skip(3) {
        let parts: Vec<&str> = arg.split(':').collect();
        let (op, sub) = (parts[0], parts[1]);
        let op = u8::from_str_radix(op.trim_start_matches("0x"), 16).expect("opcode");
        let sub = u8::from_str_radix(sub.trim_start_matches("0x"), 16).expect("subcommand");
        let off = parts
            .get(2)
            .map(|s| u32::from_str_radix(s.trim_start_matches("0x"), 16).expect("offset"))
            .unwrap_or(0);
        let len = parts
            .get(3)
            .map(|s| u16::from_str_radix(s.trim_start_matches("0x"), 16).expect("length"))
            .unwrap_or(0);

        let mut m = machine(&blob, init);
        let mut h = [0u8; 4];
        for i in 0..4 {
            h[i] = m.soc.read8(0x1C09700 + 8 + i as u32);
        }
        let handle = u32::from_le_bytes(h);

        for i in 0..64u32 {
            m.soc.write8(CBW + i, 0);
        }
        for (i, b) in [0x55u8, 0x53, 0x42, 0x43].iter().enumerate() {
            m.soc.write8(CBW + i as u32, *b);
        }
        m.soc.write8(CBW + 12, 0x80); // Data-In
        m.soc.write8(CBW + 14, 10); // CDB length
        m.soc.write8(CBW + 15, op); // CDB[0] = opcode
        m.soc.write8(CBW + 16, sub); // CDB[1] = subcommand
        for (i, b) in off.to_be_bytes().iter().enumerate() {
            m.soc.write8(CBW + 17 + i as u32, *b); // CDB[2..5]
        }
        for (i, b) in len.to_be_bytes().iter().enumerate() {
            m.soc.write8(CBW + 21 + i as u32, *b); // CDB[6..7]
        }
        for i in 0..0x40u32 {
            m.soc.write8(RESP + i, 0xEE);
        }

        m.cpu.pc = HANDLER;
        m.cpu.sp = SP0;
        m.cpu.regs[0] = CBW;
        m.cpu.regs[1] = RESP;

        let mut seen: Vec<&str> = Vec::new();
        let mut steps = 0u32;
        let mut err = None;
        while steps < 300_000 && m.cpu.pc != EPILOGUE {
            match m.run(1) {
                Ok(()) => {}
                Err(e) => {
                    err = Some(format!("{e}"));
                    break;
                }
            }
            steps += 1;
            for (a, name) in BRANCHES {
                if m.cpu.pc == *a && !seen.contains(name) {
                    seen.push(name);
                }
            }
        }
        let mut resp = vec![0u8; 16];
        for i in 0..16u32 {
            resp[i as usize] = m.soc.read8(RESP + i);
        }
        let hex: Vec<String> = resp.iter().map(|b| format!("{b:02X}")).collect();
        let changed = m.changed_sectors();
        let ch: Vec<String> = changed
            .iter()
            .map(|(off, d)| format!("{off:#08x}:{}b", d.iter().filter(|b| **b != 0).count()))
            .collect();
        println!(
            "   flash-changed=[{}]",
            ch.join(" ")
        );
        println!(
            "{op:02X}:{sub:02X} off={off:#08x} len={len:#06x} flash_handle={handle:#010x} branch={:<16} done={:<5} steps={steps:<7} resp=[{}]{}",
            seen.join(","),
            m.cpu.pc == EPILOGUE,
            hex.join(" "),
            err.map(|e| format!("  stopped: {e}")).unwrap_or_default()
        );
    }
}
