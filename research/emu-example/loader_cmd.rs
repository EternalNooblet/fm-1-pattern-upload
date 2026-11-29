//! Drive the real WL82 loader's SCSI private-command handler and record what it does.
//!
//! The loader registers a callback at 0x1C03E4A, entered as
//!     handler(cbw: *const u8, resp: *mut u8)
//! It reads the SCSI opcode at cbw+15 (CDB[0]) and the subcommand at cbw+16
//! (CDB[1]) and dispatches at 0x1C04198.
//!
//! Two of the hooks it calls live in mask ROM and are supplied by the USB stack
//! on the real chip: `[handle+36]` hands a buffer to the host (data-in) and
//! `[handle+40]` fills a buffer from the host (data-out). With `--stub-io` they
//! are pointed at a bare `rts`, so the handler's own flash logic runs and the
//! emulated NOR is the ground truth for what it programmed.
use fm1_core::Bus;
use fm1_soc::machine::{Machine, Options};

const HANDLER: u32 = 0x1C03E4A;
const CBW: u32 = 0x1C0D000;
/// The hook's second argument: the protocol documentation says "a small temporary
/// buffer (usually 64 bytes long)".
const RESP: u32 = 0x1C0D200;
const RESP_LEN: u32 = 64;
const SP0: u32 = 0x1C0D404;
/// `r0 = r5; sp += 308; {pc, r15-r4} = [sp++]`. At 0x1C04B62 r0 is the return value:
/// 1 = "this is my command", 0 = "not mine, let the SCSI layer answer it".
const EPILOGUE: u32 = 0x1C04B62;
const STATE: u32 = 0x1C09700; // r13 in the handler
const STUB: u32 = 0x1C0E300; // a bare `rts` for the mask-ROM transport hooks
const READBUF: u32 = 0x1C09600; // r8 in the handler: FD05 reads flash into here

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
    (0x1C0466C, "FC12"),
    (0x1C046FE, "FC13"),
    (0x1C0477C, "FC0C"),
    (0x1C047EA, "FC0E"),
    (0x1C04874, "FC14"),
    (0x1C04886, "FC16"),
    (0x1C04B60, "epilogue"),
    (0x1C043AC, "FD05-read-loop"),
    (0x1C044FE, "FB04-write-loop"),
];

fn rd32(m: &mut Machine, a: u32) -> u32 {
    let mut b = [0u8; 4];
    for i in 0..4 {
        b[i] = m.soc.read8(a + i as u32);
    }
    u32::from_le_bytes(b)
}

fn hex(v: &[u8]) -> String {
    v.iter().map(|b| format!("{b:02X}")).collect::<Vec<_>>().join(" ")
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let stub_io = args.iter().any(|a| a == "--stub-io");
    let pos: Vec<&String> = args.iter().skip(1).filter(|a| !a.starts_with("--")).collect();
    let path = pos.first().expect("usage: loader_cmd IMAGE [INIT] [--stub-io] OP:SUB[:OFF[:LEN]] ...");
    let init: u32 = pos.get(1).and_then(|s| s.parse().ok()).unwrap_or(20_000_000);
    let blob = std::fs::read(path).expect("read loader");
    let base = 0x1C02000u32;
    eprintln!(
        "image {} bytes at {:#x}; init up to {} steps; mask-ROM I/O hooks {}",
        blob.len(),
        base,
        init,
        if stub_io { "stubbed with rts" } else { "left as the loader made them" }
    );

    // One machine for the whole sequence: its flash is the ground truth.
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
    let mut done = 0u32;
    while done < init {
        if m.run(1000).is_err() {
            break;
        }
        done += 1000;
        if rd32(&mut m, STATE + 8) != 0 {
            break;
        }
    }
    let handle = rd32(&mut m, STATE + 8);
    eprintln!("loader init: {done} steps, flash driver table at {handle:#010x}");

    if stub_io {
        // rts = 0x0080 in pi32v2 (as at 0x1C03498).
        m.soc.write8(STUB, 0x80);
        m.soc.write8(STUB + 1, 0x00);
        for off in [36u32, 40] {
            for i in 0..4u32 {
                m.soc.write8(STATE + off + i, ((STUB >> (8 * i)) & 0xFF) as u8);
            }
        }
        eprintln!("mask-ROM transport hooks ([state+36] rx, [state+40] tx) -> rts at {STUB:#x}");
    }

    for arg in pos.iter().skip(2) {
        let parts: Vec<&str> = arg.split(':').collect();
        let op = u8::from_str_radix(parts[0].trim_start_matches("0x"), 16).expect("opcode");
        let sub = u8::from_str_radix(parts[1].trim_start_matches("0x"), 16).expect("subcommand");
        let off = parts
            .get(2)
            .map(|s| u32::from_str_radix(s.trim_start_matches("0x"), 16).expect("offset"))
            .unwrap_or(0);
        let len = parts
            .get(3)
            .map(|s| u16::from_str_radix(s.trim_start_matches("0x"), 16).expect("length"))
            .unwrap_or(0);

        // The payload the loader would have received from the host: a known pattern,
        // placed where it expects it (buf = handle + 0x14).
        // A write command carries a payload; a read command must not, so the buffer is
        // poisoned with 0xCC first and any hit can only have come from the flash.
        let pat = parts
            .get(4)
            .map(|s| u8::from_str_radix(s.trim_start_matches("0x"), 16).unwrap_or(0xA0))
            .unwrap_or(0xA0);
        let carry = op == 0xFB;
        for i in 0..512u32 {
            let b = if carry { pat.wrapping_add((i & 0xFF) as u8) } else { 0xCC };
            m.soc.write8(handle + 0x14 + i, b);
        }

        for i in 0..64u32 {
            m.soc.write8(CBW + i, 0);
        }
        for (i, b) in [0x55u8, 0x53, 0x42, 0x43].iter().enumerate() {
            m.soc.write8(CBW + i as u32, *b);
        }
        m.soc.write8(CBW + 12, if op == 0xFD { 0x80 } else { 0x00 });
        m.soc.write8(CBW + 14, 10);
        m.soc.write8(CBW + 15, op);
        m.soc.write8(CBW + 16, sub);
        for (i, b) in off.to_be_bytes().iter().enumerate() {
            m.soc.write8(CBW + 17 + i as u32, *b);
        }
        for (i, b) in len.to_be_bytes().iter().enumerate() {
            m.soc.write8(CBW + 21 + i as u32, *b);
        }
        for i in 0..RESP_LEN {
            m.soc.write8(RESP + i, 0xEE);
        }

        m.cpu.pc = HANDLER;
        m.cpu.sp = SP0;
        m.cpu.regs[0] = CBW;
        m.cpu.regs[1] = RESP;

        let mut seen: Vec<&str> = Vec::new();
        let mut steps = 0u32;
        let mut err = None;
        while steps < 400_000 && m.cpu.pc != EPILOGUE {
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
        let mut resp = [0u8; 16];
        for i in 0..16u32 {
            resp[i as usize] = m.soc.read8(RESP + i);
        }
        let fl: Vec<u8> = (0..16).map(|i| m.soc.flash.mem[off as usize + i]).collect();
        let rb: Vec<u8> = (0..16).map(|i| m.soc.read8(READBUF + i)).collect();
        let changed = m.changed_sectors();
        let _ = &done;

        println!(
            "{op:02X}:{sub:02X} off={off:#08x} len={len:#06x} init={done} handle={handle:#010x}"
        );
        println!(
            "     branch={:<30} returns={} steps={steps:<7}{}",
            seen.join(","),
            m.cpu.regs[0],
            err.map(|e| format!("  stopped: {e}")).unwrap_or_default()
        );
        println!("     resp   =[{}]", hex(&resp));
        println!("     flash  =[{}]", hex(&fl));
        println!("     readbuf=[{}]", hex(&rb));
        // Where the loader put the bytes it read out of flash.
        let want: Vec<u8> = m.soc.flash.mem[off as usize..off as usize + 8].to_vec();
        let mut hits = Vec::new();
        let mut a = 0x1C00000u32;
        // An erased (0xFF) stretch matches too much RAM to mean anything.
        while a < 0x1C20000 && want.iter().any(|b| *b != 0xFF) {
            let ok = (0..8u32).all(|i| m.soc.read8(a + i) == want[i as usize]);
            if ok {
                hits.push(format!("{a:#010x}"));
                a += 8;
            } else {
                a += 4;
            }
        }
        println!("     ram_hits=[{}]", hits.join(" "));
        println!("     changed_sectors={}", changed.len());
    }
}
