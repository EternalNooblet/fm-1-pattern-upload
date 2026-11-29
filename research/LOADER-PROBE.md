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

## Conclusion

The actual loader cannot be executed faithfully in the current emulator
without the WL82 mask-ROM decompressor or a dump of the decompressed loader.
This is an emulator/ROM gap, not a host-tool gap. The no-hardware proof that
does run is `fm1-record/test_virtual_loader_upload.py`: the real `--device`
path enumerates a strict WL82 mass-storage device, performs the full write and
verify, and the resulting flash boots official V16 with the pattern.

To finish the remaining link, one of these is needed:

- a WL82 mask-ROM dump (or an emulator that models its decompressor), or
- the physical FM-1 for the first `--dump-bank` / upload run.
