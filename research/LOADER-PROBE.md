# Actual WL82 loader probe

Goal: run the FM-1's real JieLi WL82 loader, not a mock, and show its MSC hook
accepts INQUIRY, FD05, FB01, FB04 and FC0C.

## What was tried

1. The hardware-tested loader blob used by `fm1-backup-restore` is
   `wl82loader.bin`:

   ```
   sha256 d41da6126760c9d66660bcc0cac8d27d221806c5e369a8036921efe68dca5376
   size   24064
   ```

2. It is MengLi/CrcDecode-scrambled. Decoded with `jl_crc_cipher` (key
   `0xFFFFFFFF`), it begins with a valid pi32v2 startup:

   ```
   01c02000  d8 e8 07 00        [--sp] = {R*2}
   01c02004  c0 ff 00 96 c0 01  R = 0x01C09600
   ...
   01c0200c  ...                ssp = 0x01C148D0
   01c02012  ...                sp  = 0x01C138D0
   01c02014  rep ...            clear BSS
   01c0204a  r4 = 0x01C0BDDC
   01c02050  reti = r4
   01c02054  rti
   ```

3. The loader was run in `fm1-emu` with the fresh `Soc`, USB cable plugged,
   at both candidate load addresses `0x1C02000` and `0x1C06000`, with the
   loader's own `sp`/`ssp` and a zeroed arglist at `0x1C0E000`.

   Result, both addresses:

   ```
   halt: Decode(UnknownInstruction {
       raw: 0x56f79dce1089d46a,
       addr: 0x01c0663a
   }) at pc 0x01c0663a
   product=None
   events=[]
   ```

4. The entry path (traced in `fm1-emu`) clears BSS and jumps to `0x1C0263A`:

   ```
   [537] c0 pc=0x01c0201a ... sp=0x1c138c4
   [538] c0 pc=0x01c0201e ... goto 0x01c0263a
   halt: Decode(UnknownInstruction {
       raw: 0x56f79dce1089d46a,
       addr: 0x01c0263a
   }) at pc 0x01c0263a
   ```

   The bytes at `0x1C0263A` are not decoded by `fm1-emu`'s pi32v2 table.
   The ISA table has a partial candidate (`b_r_addr_mov_r` for the 4-byte
   window), but the following instructions are also outside what the emulator
   can run. This is the loader's protected/packed body, not the startup stub.

5. The `rti` target `0x1C0BDDC` is not plain code in the decoded blob:

   ```
   offset 0x5ddc: 34 ad 8b 00 e3 62 ab 27 2f 82 d6 2e 09 b0 de 96 ...
   ```

   It is compressed/packed data. The startup stub must decompress it before
   `rti`, but the decompressor is not part of the blob: it is the WL82 mask
   ROM's routine / hardware path. `fm1-emu` does not model the mask ROM
   decompressor, so the stub returns without producing code and the CPU runs
   into the packed data at `0x1C0663A`.

6. The official V16 package's `ota.bin` was also extracted and decompressed
   (`usb_hid_ota.bin`, 23324 bytes, SHA-256
   `42798ffc24f385302f07865216726fbdd0bfeff1339bdd909edcc93f3b1bb53c`).
   That is the OTA update loader at `0x1C0A800`, not the mass-storage RAM
   loader, so it does not answer the INQUIRY/FD05/FB01/FB04/FC0C question.

## JieLi AC79 SDK check

The JieLi `fw-AC79_AIoT_SDK` tree (`AC79NN_SDK_V1.2.1_2023-12-13`) was fetched.
It contains another loader binary:

```
cpu/wl82/tools/wl82loader.bin
sha256 d9de9f1c81a3bb52998e5bced678f0ca851223014a7d43965b03f0719a44eb55
size   30720
```

Decoded with the same MengLi cipher it starts like the FM-1 blob. Running it in
`fm1-emu` at `0x1C02000` and `0x1C06000` gave:

```
halt: Decode(UnknownInstruction {
    raw: 0x00000000ffff,
    addr: 0x00050004
}) at pc 0x00050004
```

That is another unmapped/packed entry, not a USB MSC response.

The SDK's `apps/common/usb/device/msd_upgrade.c` is the **application's**
`private_scsi_cmd`: for FB/FD/FC it calls `go_mask_usb_updata()` and resets into
the mask-ROM update mode. It is not the RAM loader's command handler. The SDK
tree has no source for `wl82loader.bin` and no decompressor for its body;
`uboot_lz4.exe` is the uboot packer, and `loader_tools/sdk.elf` is the SD
loader (`AC79NN SD_LOADER`), not the USB loader.

So the SDK confirms the protocol family but does not provide the unpacked
loader or its decompressor.

## The blocker was the decode, not the loader

The earlier "packed body" reading was wrong. The MengLi cipher stream restarts
every **512 bytes**, not once per file. The loader's own startup says so: it
sets `r1 = 512` and calls the block routine twice.

```asm
1c0265e:  call 0x1C02084
1c02662:  r1 = 512
1c02666:  call 0x1C02024
1c0266a:  call 0x1C02084
1c0266e:  r0 = r0 + 512
1c02672:  r1 = 512
1c02676:  call 0x1C02024
```

Decoding block-by-block and disassembling with JieLi's own pi32v2 objdump
(`pkgman.jieliapp.com/s/linux-toolchain`, clang/LLVM 4.0.1) gives clean code
and real strings:

```text
0x59fb  run loader ok
0x5a5e  Hello wl82 Loader %s %s, %d
0x5b8b  ERROR: invalid offset(0x%x) or data length(0x%x)
0x5bf1  norflash_read_id: 0x%x capacity: 0x%x  %d(Kbytes)
```

Reproduce with `research/decode_loader.py` and `research/loader_commands.py`;
the captured run is `research/PROOF-REAL-LOADER.txt`.

## What the real loader says about our protocol

The loader is not a mass-storage stack. It is the `private_scsi_cmd` hook the vendor's
mass-storage layer gives first refusal on every CBW:

```c
/* AC79 SDK, apps/common/usb/device/msd.c */
if (private_scsi_cmd(usb_device, &(msd_handle[usb_id]->cbw))) {
    ... handled ...
} else {
    switch (msd_handle[usb_id]->cbw.operationCode) {
    case INQUIRY:        /*0x12*/ inquiry(usb_device);         break;
    case READ_CAPACITY:  /*0x25*/ read_capacity(usb_device);   break;
    case READ_10:        /*0x28*/ ... case WRITE_10: /*0x2a*/ ...
```

The loader's entry clears the return value and only its FD/FB/FC handlers set it:

```asm
1c03e6e:  r5 = 0            ; "not mine"
...
1c04b5e:  r5 = 1            ; "mine"
1c04b60:  r0 = r5           ; the value private_scsi_cmd returns
1c04b62:  sp += 308
```

Dispatch is at `0x1C04198`, on the SCSI opcode at `cbw+15` and the subcommand at
`cbw+16`. Its jump tables resolve:

```text
FD:05 -> 0x01c0437c     FB:01 -> 0x01c04458     FC:0A -> 0x01c0462c
FD:07 -> 0x01c043de     FB:04 -> 0x01c044be     FC:0C -> 0x01c0477c
```

Those are the five commands `fm1-record/fm1_loader.py` sends, and the fields line up
byte for byte: opcode `CDB[0]`, subcommand `CDB[1]`, address `CDB[2..5]` big-endian,
length `CDB[6..7]` big-endian.

## Executed: the loader really programs the flash

`research/emu-example/loader_cmd.rs` runs the decoded loader, lets its own init install
the flash driver table, and calls `0x1C03E4A` with a real CBW.
`research/emu-example/apply-spi0-dma.py` adds the two things fm1-emu lacked: SPI0's DMA
window (`0x11C0C`/`0x11C10`) and opcode `0x3B` (fast read).

One machine, one flash, in order:

```text
FB:04 0x0E3000 256  returns=1  changed_sectors=1  flash=[5A 5B 5C 5D 5E 5F 60 61 ...]
FD:05 0x0E3000 256  returns=1  readbuf=[5A 5B 5C 5D 5E 5F 60 61 ...]
FB:01 0x0E3000      returns=1  flash=[FF FF FF FF ...]
FD:05 0x0E3000 256  returns=1  readbuf=[FF FF FF FF FF FF ...]
FB:04 ... pattern C0 returns=1 flash=[C0 C1 C2 C3 ...]  FD:05 reads it back
```

The SPI0 traffic of that FB04 is `0x05` read status, `0x06` WREN, `0x02` page program,
three address bytes, then a 256-byte DMA -- the loader's own driver.

And the other half, from the same run:

```text
12:00 INQUIRY        returns=0
25:00 READ CAPACITY  returns=0
00:00 TEST UNIT READY returns=0
03:00 REQUEST SENSE  returns=0
1a:00 MODE SENSE     returns=0
28:00 READ(10)       returns=0
2a:00 WRITE(10)      returns=0
```

## The hook contract, from the protocol notes

`research/jl-uboot-tool/docs/usb-loader-v2.md` was written from hardware use of these
chips. It gives the arglist the Boot ROM hands a loaded image, the hook signature and the
return rule -- and all three match the blob:

```c
struct jl_loader_args {
  void (*msd_send)(void *, int);                 /* -> [state+36] */
  void (*msd_recv)(void *, int);                 /* -> [state+40] */
  int (**msd_hook)(struct usb_msc_cbw *, void *);
  uint32_t arg; uint32_t wtw;
};
/* "The code may then setup a MSC command hook, which will receive all commands
   *first*, and then if the hook returned a nonzero, then the command won't be
   processed by the UBOOT implementation." */
int my_hook(struct usb_msc_cbw *cbw, uint8_t *pbuff) { switch (cbw->cb[0]) { ...
```

It also says the second argument is "a small temporary buffer (usually 64 bytes long)",
and that "the UBOOT1.00 variant is provided by the on-chip Boot ROM".

## Conclusion

**The write is proven.** FB01 erases and FB04 programs the emulated NOR through the
loader's own SPI driver (WREN, page program, address, DMA), and FD05 reads the bytes back
byte-exact. The CBW layout our host writes is the layout the loader decodes.

**Enumeration is not proven, and cannot be from what is here.** The executed loader
returns 0 ("not mine") for INQUIRY, READ CAPACITY, TEST UNIT READY, REQUEST SENSE,
MODE SENSE, READ(10) and WRITE(10) -- it answers none of them, and no 36-byte INQUIRY
reply exists in this repository. The protocol notes say the enumerator is the on-chip
Boot ROM, which is consistent with every measurement and explains why the host installs a
loader at all, but that is documentation, not execution.

No artifact carries the enumerator:

```text
XIP image             no 'USBC', 'USBS', 'UDISK', 'INQUIRY', 'WL82', 'UBOOT'
FM-1-V16.fwsc package no 'UBOOT1.00', 'UBOOT2.00', 'UDISK'
flash/ram dumps       no 'UBOOT1.00', 'UBOOT2.00', 'UDISK'
```

The AC79 SDK's `msd.c` is app-side source that is not in the FM-1 image and was never
built for pi32v2 or run here.

So the enumeration clause needs the unit. The shortest test is one INQUIRY (`0x12`, 36
bytes) and one READ CAPACITY (`0x25`) against the loader-mode device, checking bytes
8..15 = `WL82` and 16..31 = `UBOOT1.00`/`UDISK` -- which is what
`fm1_upload.py --device --dump-bank` does before it reads the bank.
