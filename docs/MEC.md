# Microchip MEC flash engine

`app/mec_models.py` identifies each model with an explicit device/sub-ID
allowlist. `app/mec.py` implements the host protocol. `firmware/mec.c` controls
QMSPI through the existing `swd.c` ARM SW-DP/AHB-AP transport. It neither
downloads a loader into target RAM nor invokes a vendor/debug application.
The selectable models and available operations are listed in the [README](../README.md).

## Connection and memory selection

The SWD application catalog contains MEC1503, MEC1527 and MEC1727. MEC1663 uses
the separate ARC/JTAG engine below. MEC1503 uses the
automatic PHCM v1 image detection described below. For MEC1527/MEC1727, the operator selects
the model and Pico SWD pins; Size is fixed at 512 KiB. The host requests CS0 and
offset/size zero (the complete flash), then requires SST25PF040C JEDEC `620613`,
capacity/length 524288, offset zero and CS0 in the response. Both read and
write images cover the complete integrated flash, including boot metadata.
There are no layout, CS or offset controls. Changing model or pins invalidates
GUI identity. Other model names and manual ranges are rejected by the host
before USB access.

`MEC_ENGINE_PROFILES` retains the 24 numeric register/identity descriptions for
research and regression tests of the existing firmware. It is not the application
catalog. The unchanged firmware wire protocol can still describe a bounded
region, but the application no longer exposes that general-purpose interface.
An EC identity and a responding flash do not establish ownership of an EC region
in shared storage.

The direct QMSPI engine uses existing board SPI pin routing. A responding supported flash
must be attached to the selected QMSPI CS. MAF flash reached through the host
and active autonomous SAF ownership are unavailable through this path. CPU
halt alone does not establish exclusive flash ownership; the BIOS host must
also be stopped. No debug-lock, OTP or pinmux override is attempted.

## Automatic MEC1503 firmware images

`MEC3OPEN` is a separate entry point; the existing `MECOPEN` protocol and the
other application profiles retain their behavior. The application requires
`MEC1503_AUTO2` before entering this profile. Silicon identity must be `002014xx`
with a valid revision and Cortex-M4. The GUI has no storage/offset inputs.

The engine reads the two four-byte boot tags at the start of each reachable
flash device. CRC-8 uses polynomial `07`, initial `00`, final XOR `55`; image
addresses are the little-endian first three bytes shifted left by eight. One
valid tag is sufficient; absent/invalid redundant tags are ignored and duplicate
pointers refer to one image. A tagged blank header is skipped because its extent
is unknown. A nonblank malformed header invalidates that candidate. Images must
start at least 256 bytes into the device, fit within it and not overlap. The
optional flash-map tag is not required to be zero: the driver uses the configured
SAF device geometry. All 12 tag bytes are preserved and checked during the session.
There is no arbitrary scan for PHCM byte patterns or laptop/OEM-name check.

`firmware/mec_image.h` and `app/mec_image.py` validate the PHCM v1 format against
MEC1503 code SRAM (`000E0000..00117FFF`). The load address and Thumb entry must
fit inside that region and the declared code length. Payload contents are opaque;
custom entry code and encrypted images need not start with ARM vectors.

| Field / region | Definition |
| --- | --- |
| Header | Bytes 0..159: 64 fields, 64 authentication, 32 reserved |
| Payload offset | Little-endian uint32 at byte 20; multiple of 64, at least 192 |
| Payload length | Little-endian uint16 at byte 16, multiplied by 64; bounded by code SRAM |
| Trailer | 96 bytes after payload; an additional 64 bytes when header byte 6 has bit 7 set |
| Image extent | Payload offset + payload length + trailer |
| Logical span | Image extent rounded up to 4096 bytes |

Read concatenates one or two logical spans in tag order. Only the header and
payload/trailer ranges contain target data; intervening gaps and trailing
alignment padding are returned as FF. The host avoids transfers for pages wholly
inside gaps. Two images keep their differences. Size is detected, not fixed at
512 KiB. The host checks silicon, capacity, backend, addresses and image geometry
again on reconnection before allowing mutations.

Erase clears only payloads and trailers, retaining headers and tags so a later
connection can locate the images without a board-specific recovery table.
Write may update headers but must retain the detected payload offset, length and
trailer size. Expansion or relocation could overwrite unrelated data and is
rejected. For each boundary sector, the Pico saves all 4096 bytes, erases it,
restores bytes outside the requested range and verifies the entire sector.
Programming a header that requires zero-to-one transitions uses the same process.
Power interruption during this read-modify-erase-restore can prevent restoration
of neighboring bytes; preservation is verified only after the operation completes.

Discovery is limited to default device boot-tag roots and PHCM v1 images. It does
not infer OTP-selected alternate tag roots, arbitrary OEM secondary firmware or
EC data partitions outside the ROM-declared images. Damaged/erased headers,
overlapping images and ambiguous flash devices stop discovery. No whole-flash
mode is exposed. These format/access limits apply independently of laptop model;
they do not guarantee that every MEC1503 board has this discoverable layout.

Host file parsing occurs before USB access, followed by comparison with the
connected target's geometry before any erase. Inputs include raw PHCM v1 images,
one/two-image Read backups, tagged SPI dumps, and a separate Lenovo capsule adapter.
The capsule GUID is `61b65ccc-0116-4b62-80ed-ec5f089ae523`, with a `50`-byte capsule
header, `_EC\x01` record at `318`, and image at `338` (offsets hexadecimal).
Outer capsule bytes are never sent to flash. A single image is duplicated only
if both target layouts match; two images keep their contents. Legacy 256 KiB
N32 images and 512 KiB paired backups remain accepted, stripping FF container
padding. Their declared extents are `38120`, producing two `39000` spans
(456 KiB total). Input gaps are masked rather than written over target data.
Validation checks structure and bounds, not board compatibility or signatures;
authentication/encryption bytes are preserved without decrypting or signing.

### Configured SAF portal

If `FLASH_MISC_CFG.SAF_MODE_EN` is set, the captive SPI controller is not
accessed directly. The driver preserves the board's configured opcodes, size,
device threshold, address mode and protection configuration. The combined size
is `FLASH_SIZE_LIM + 1`; `FLASH_THR` is the second device's base (or beyond the
limit for a single device). Candidate tag blocks are read at zero and, when
present, that second-device base. The DFP's 128 MiB memory-map region is only
an address-space bound, not a physical flash capacity.

| Resource | Address / value |
| --- | --- |
| ECP command / flash address / start / buffer | `40008018 / 1C / 20 / 24` |
| Status / interrupt enable | `40008028 / 2C` |
| Size limit / second-device threshold / configuration | `40008030 / 34 / 38` |
| EC portal busy | `40008044`, bit 0 |
| CS0 opcode words A/B/C | `4000804C / 50 / 54` |
| CS1 opcode words A/B/C | `4000805C / 60 / 64` |
| SRAM transfer buffer | `0011FFC0..0011FFFF` (64 bytes, saved/restored) |

With the core halted and watchdog disabled, a portal command contains `0A` in
bits 7:0, operation (0 read / 1 write / 2 erase) in bits 15:8, and byte length
in bits 31:24. Reads and writes use 64-byte chunks; erase length encoding zero
selects 4 KiB. The driver polls DONE, rejects access/range/controller errors,
and bounds all requests. A busy portal or pending enabled completion interrupt
prevents entry. No target code is executed. The SRAM buffer and portal controls
are restored before read-only cleanup resumes the original core state.
Outstanding DMA or failed cleanup prevents resume and buffer restoration.
Mutations/faults keep the core halted and watchdog disabled for power cycling.
The normal single-core USB command path uses static page/hex buffers to leave
MCU stack space for SWD and discovery.

Missing program/4 KiB erase/write-enable opcodes disable mutations. Physical
flash protection and SAF access controls can still reject a command; the engine
reports the error and stops. It never writes protection or configuration registers.
The host CPU must be stopped: halting the EC does not stop host flash accesses,
and portal arbitration is not exclusive ownership of the EC image contents.

When SAF is disabled, the existing direct QMSPI path discovers a supported
Winbond flash. MEC1503 additionally accepts `EF4019` (32 MiB) and `EF4020`
(64 MiB), using dedicated four-byte commands `13 / 12 / 21` for read/program/
4 KiB erase. These commands do not change the flash's global address mode.
The legacy raw-region path keeps its original flash allowlist and 24-bit commands.

### Image evidence and software validation

Microchip's official [Everglades SPI image generator and documentation](https://github.com/MicrochipTech/CPGZephyrDocs/tree/e98e827058ac3653a2368550d27bb112112fe948/MEC1501/SPI_image_gen)
provide configurable image count, locations, payload offsets, load and entry
addresses, authentication and encryption. The vendor tool was run only on
synthetic 8 KiB payloads for format verification; it is not shipped or used at
runtime. Its SHA-256 is
`bf6a5f07d5e373173beed53215e06c32e4395f60d5cec1233835a892a8354512`.
The [reference fixture](../tests/fixtures/mec1503_image_evidence.json) records the
source revision, synthetic header bytes and independently observed extents for
default, relocated-payload and encrypted images. Both Python and native C
parsers are checked against these values. No real firmware or private keys are
included. The [MEC1501 family data sheet](https://github.com/MicrochipTech/CPGZephyrDocs/blob/e98e827058ac3653a2368550d27bb112112fe948/MEC1501/MEC1501_Datasheet.pdf)
and the exact MEC1503 DFP entries establish the memory/register bounds.

Official Lenovo [N32UL16W](https://download.lenovo.com/pccbbs/mobiles/n32ul16w.zip)
and [N32UL20W](https://download.lenovo.com/pccbbs/mobiles/n32ul20w.zip) provide
N32HT52W and N32HT53W EC capsules. Extracted 256 KiB image SHA-256:

| Image | SHA-256 |
| --- | --- |
| N32HT52W | `cf9eab19c593b609693dcfece232d5b8734f4fcc7ce8938a15e1a1c4798143f6` |
| N32HT53W | `4418da1f6cb6a293fff418a7165cef1957fd127b251b006ec720f3e6b7dc9514` |

The supplied NM-D341 EC SPI dump has tags `100000F7 000C00A9 00000055`;
both extracted images match the official N32HT53W image above. The separate
main-BIOS dump fails this profile's boot-tag check. These files were used for
local parser checks; proprietary firmware bytes are not test fixtures.

Native tests run production firmware/router code against independent SAF
register/DMA/NOR and QMSPI/NOR models. They cover one/two-image roundtrips with
different lengths and payload offsets, 256-byte-aligned placements, missing or
duplicate tags, encrypted trailers and header updates requiring sector erase;
32/64 MiB devices, second-device placement, addresses above 16 MiB, unchanged
surrounding data including non-FF gaps/tails, erase/reconnect/restore, invalid or ambiguous tags/headers,
protection, reset/configuration changes, timeouts, lost SWD and cleanup. Host
tests cover all file formats, verification failures, pre-USB validation and
identity checks; GUI tests use temporary settings with no USB discovery.
This verifies software behavior; it does not establish physical SWD availability
or board access. The first hardware test must establish those conditions.

Register definitions come from the exact MEC1503H_L1_3Y and MEC1503H_L1_SZ
EDC entries in the Microchip MEC15xx DFP linked below (archive SHA-256
`493a98ba02bc204258e8a8e2ee37cba269406146c36d9e2bf9bc159b5acdd514`).
The [Zephyr Microchip SAF driver](https://github.com/zephyrproject-rtos/zephyr/blob/main/drivers/espi/espi_saf_mchp_xec.c)
corroborates portal sequencing; the Pico implementation is original code using
SWD instead of code running on the EC. The Winbond
[W25Q256JV data sheet](https://www.mouser.com/catalog/specsheets/Winbond%20Electronics%20Corporation_08-25-2025_W25Q256JV.pdf)
and [W25Q512JV data sheet](https://www.mouser.com/catalog/specsheets/Winbond_W25Q512JV%20Datasheet.pdf)
document the four-byte instructions.

## Registers and transfers

| Resource | Retained MEC170x engine | Other engine profiles |
| --- | --- | --- |
| QMSPI | `40005400` | `40070000` |
| Watchdog control | `40000004` | `40000404` |
| QMSPI sleep enable | `40080140`, bit 8 | same |
| Chip identity | byte ID `400FFF20`, revision `+21` | bytes `400FFF1C..1F`: revision, sub-ID, device low, device high |
| SAF ownership | no SAF block accessed | `40008038`, enable bit 12 |

Entry checks Cortex-M4 and the selected identity before peripheral writes.
It halts the core, disables its watchdog, ungates QMSPI, checks that the
controller/FIFOs/interrupts are idle and saves control settings. Mode 0,
clock divider 48, direct single-lane transfers and no DMA are selected.
MEC150x/1515 and MEC170x expose only CS0 in this implementation.

Transfers use up to eight FIFO bytes and keep CS asserted across command,
address and data. Aligned FIFO doubleword accesses move four bytes; byte
accesses handle remainders. Transfer-complete, error flags and receive counts
are checked. CS closes on the final transfer; cleanup issues STOP with CLOSE,
clears pending buffers/status, disarms WEL, and restores saved controls.

SPI opcodes: JEDEC `9F`, status `05`, WREN `06`, WRDI `04`, read `03`,
4 KiB erase `20`, 256-byte page program `02`. Winbond also reads status
registers with `35` and `15`; SST25PF040C has only the first status register.
Write enable is checked before every mutation. Protection is never cleared.
Erase verifies every erased byte; page programming verifies its readback;
the host also verifies the complete written image. Plain Read is one pass.

Each operation checks identity, halted/reset state, mode and SAF ownership.
Any failure latches the session inactive for further operations. Commands
have a 30-second budget (90 seconds for automatic MEC1503 erase/write with
boundary-sector restoration), hardware polls have shorter bounded timeouts, and
idle sessions close after 30 seconds. Cleanup gets a separate 1.5-second
budget and releases Pico GPIOs even if the target has stopped responding.
After a mutation or fault, cleanup keeps the core halted and watchdog off;
the operator must power-cycle after restoring the image.

## USB commands

All commands support the existing tagged request/reply framing.

```text
MECOPEN model swdio swclk cs offset_hex size_hex
MEC3OPEN swdio swclk
MECCHECK
MECREAD relative_address_hex
MECERASE relative_address_hex
MECWRITE relative_address_hex 512_hex_digits
MECCLOSE
```

`MECOPEN` returns `DPIDR`, eight-digit `SOC`, six-digit `JEDEC`, decimal
`CAPACITY`, `OFFSET`, `SIZE`, `CS`, and hexadecimal `SR1`, `SR2`, `SR3`.
`MECREAD`/`MECWRITE` operate on 256 bytes; `MECERASE` operates on 4096 bytes.
Addresses are relative to the selected region, aligned to the operation size.
`CAPS` advertises `MEC_SWD1`. `RELEASE` and `ENDSESSION` close the session.
`MEC3OPEN` additionally requires `MEC1503_AUTO2` and returns `DPIDR`, `SOC`,
decimal `CAPACITY`, `COUNT=1|2`, then `BASE0`, `SPAN0`, `PAYLOAD0`, `LENGTH0`,
`FLAGS0` and the corresponding five fields for image 1. Unused image-1 fields
are zero. `BASE` uses eight hex digits, `FLAGS` two hex digits; spans, payload
offsets and lengths are decimal bytes. `SIZE` is the sum of spans, followed by
`BACKEND=SAF|SPI` and `WRITABLE=0|1`. The page/erase commands use eight-digit
logical addresses within this view; neither physical offsets nor raw BIOS
addresses are accepted. Legacy `MECOPEN` retains its six-digit page addresses
and existing operation behavior. AUTO1 clients must update alongside the UF2.
The USB router blocks commands for another hardware engine while MEC owns
the connection; HELLO/CAPS/INFO/SYNC remain available.

## Evidence and distinctions

- [Microchip MEC15xx DFP 1.5.204](https://packs.download.microchip.com/Microchip.MEC15xx_DFP.1.5.204.atpack)
  and [MEC17xx DFP 1.10.253](https://packs.download.microchip.com/Microchip.MEC17xx_DFP.1.10.253.atpack):
  EDC device IDs and SVD QMSPI/watchdog/PCR layouts. Numeric facts, package
  names, source members and archive SHA-256 values are recorded in
  [the test fixture](../tests/fixtures/mec_profile_evidence.json).
- [MEC152x DS00003427F](https://ww1.microchip.com/downloads/aemDocuments/documents/CPG/ProductDocuments/DataSheets/MEC152x-Data-Sheet-DS00003427F.pdf):
  table 1-1, identity bytes, watchdog chapter 18, QMSPI chapter 36.
- [MEC170x DS00002206H](https://ww1.microchip.com/downloads/aemDocuments/documents/CPG/ProductDocuments/DataSheets/MEC170x-Data-Sheet-DS00002206H.pdf):
  model IDs, watchdog and QMSPI chapter 38, including its different base.
- [MEC172x DS00003583F](https://ww1.microchip.com/downloads/aemDocuments/documents/CPG/ProductDocuments/DataSheets/MEC172x-Data-Sheet-DS00003583F.pdf):
  table 1-1 and QMSPI chapter 40. Its `002294xx` MEC1728 identity also appears
  as MEC1724/SZ in the newer DFP; these labels are not distinguishable by ID.
- [Microchip SAF definitions in Zephyr HAL](https://github.com/zephyrproject-rtos/hal_microchip/blob/a00ddb1e48a236801bb7e1f264d7bbcc0d040027/mec/mec1501/component/espi_saf.h):
  SAF enable bit; corroborated by the DFP SVD files.
- [SST25PF040C DS20005397F](https://ww1.microchip.com/downloads/aemDocuments/documents/MPD/ProductDocuments/DataSheets/SST25PF040C-4-Mbit-3.3V-SPI-Serial-Flash-20005397F.pdf):
  JEDEC `620613`, 512 KiB, page program, sector erase and protection bits.
- [Winbond W25Q128JV](https://www.winbond.com/resource-files/w25q128jv%20revf%2003272018%20plus.pdf):
  standard SPI commands, 4 KiB sectors, page boundaries, status and WPS.

The DFP's MEC1521/2MW ID uses sub-ID `33`; the later data sheet identifies
that package as `35`. The MEC1521 model accepts the documented `33/34/35`
set, without promising an exact package inference. DFP `DeviceIDSector`
metadata starts at `400FFF1E` but its masked value includes sub-ID; the driver
reads the actual SVD/data-sheet register bytes starting at `400FFF1C`.
The DFP's generic 128 MB flash address region is not a physical flash capacity.

MEC1757B/9UW exposes IMSPI at `40220000` instead of QMSPI and its `A9` sub-ID
is rejected. MEC14xx/141x/142x use MIPS/ICSP/EJTAG, requiring a separate
transport and memory-access implementation; none are aliases for this driver.
Additional ordering suffixes need their documented IDs/layouts checked before
they can be included. EEPROM/RPMC/OTP are outside the main SPI flash image.

## MEC1663 ARC/JTAG engine

`firmware/jtag_io.c` streams complete scans through PIO and DMA. The PIO loop
has six cycles per bit at 6 MHz, producing 1 MHz TCK during each scan. TMS/TDI
use GPIO masks so pins need not be adjacent. Only selected GPIOs belong to PIO.
Each request emits exactly the specified clocks and returns to a low TCK; DMA,
PIO and GPIO ownership are released on close, including transfer timeouts.
The optional nTRST output is held high, not pulsed to reset a running target.

`firmware/arc.c` ends IR/DR scans in Update, avoiding accidental transactions
caused by entering Run-Test/Idle. Address/data/command are set before deliberate
Idle entry; status bit RD is polled with a deadline and FL stops the transaction.
The ARC6xx manufacturer/type fields are checked. Boundary-scan TAPs are rejected
with `ARC_DEBUG_TAP`; no undocumented strap override is issued. Actual silicon
bytes at `FFFF20/21` are recorded and rechecked during the session, not used as
a claimed exact-package allowlist. The user selects MEC1663.

`firmware/mec1663.c` implements fixed main-flash geometry `000000..03FFFF`.
It halts the core through AUX_DEBUG.FH, preserves/disables the watchdog at
`F00404`, enables flash register control and selects the main array while
preserving protection settings. Every request checks core halt, identity,
configuration and controller status. Boot/data read protection prevents an
incomplete backup. Boot lock permits read but prevents programming/erase.

Reads sample each 32-bit word twice; disagreement requires a third sample and
an exact majority. Three differing values fail. Erase uses 2 KiB page commands
and verifies all erased words. Programming uses 256-byte USB blocks, checks
zero-to-one transitions before writing a block, polls the data FIFO and
controller, and verifies the block. The application additionally verifies the
complete image. EEPROM registers and emergency erase are never used.

Read-only cleanup restores configuration/watchdog and the original core state.
Mutations and faults keep the core halted and watchdog disabled. Cleanup has
a separate bounded deadline; sessions expire after 30 seconds without requests.
USB ownership blocks other hardware engines until RELEASE/ENDSESSION/close.

```text
MEC16OPEN tms tck tdi tdo trst
MEC16CHECK
MEC16READ address_hex
MEC16ERASE address_hex
MEC16WRITE address_hex 512_hex_digits
MEC16CLOSE
```

`trst=-1` omits that GPIO. Addresses use six hex digits, with 256-byte alignment
for reads/writes and 2048-byte alignment for erase. OPEN returns TAP (8 hex), SOC
(4 hex), SIZE=262144, STATUS (8 hex) and WRITABLE=0|1. `MEC1663_JTAG1` is required
before opening. Commands have 30-second budgets; host timeouts are 35 seconds.
The inherited host transfer loops retain the existing SWD command names and
4 KiB sectors as defaults, while MEC1663 overrides its prefix and erase geometry.

Native tests run production ARC code against an independent IEEE 1149.1 TAP,
checking actual transaction counts and halt/resume. A separate controller model
runs the production flash engine and USB routing through full 256 KiB roundtrips,
reconnect-after-erase, stale identities/configuration, protection, glitches,
timeouts and cleanup faults. It asserts EEPROM and the simulated memory beyond
256 KiB are unchanged. Host tests cover full transfers, protocol/size checks,
error propagation and worker ordering. GUI tests use temporary settings with
discovery disabled and verify JTAG pin controls without changing SWD selections.

## ARC/JTAG research evidence

Research reviewed on 2026-12-04 concerns classic MEC1653 and MEC1663, with
operations restricted to EC firmware. Application availability is recorded in
the README. The MEC1663 implementation above adopts 256 KiB at the user's explicit
request; the unresolved observations below are retained for first-board testing.
These parts require an ARC debug transport; the ARM SWD/QMSPI
register descriptions above cannot be reused as chip profiles.

### Reference implementation and memory boundaries

[Glasgow's MEC16xx implementation](https://github.com/GlasgowEmbedded/glasgow/blob/7e05f1304476b40f17d82fbfd9c0329ffe380862/software/glasgow/applet/program/mec16xx/__init__.py)
declares physical MEC1663 testing in January 2024. The inspected file's SHA-256
is `fa880bd4ec0f4b67fe31e876069e9bdd439745d7dfc9526d4a01177530466ad5`.
It bounds read sizes and input files to `0x40000` bytes, but its normal whole-array
erase can erase beyond the input length. Spark uses page erase instead.
Capacity is supplied by the caller, not detected from a
MEC1663-specific identifier. Its ARC6xx TAP check identifies the processor
family. Reads use repeated samples because single reads can return incorrect
data. Protected ranges cause failure unless an explicit partial-access option
is requested. Neither partial backups filled with FF nor skipped writes meet
the complete-image requirement here. Its emergency erase affects flash and
EEPROM and is incompatible with preserving non-firmware data.

A [published MEC1663 hardware-session log](https://gsm.in.ua/threads/mec1663-lenovo-t14-nm-c931-1st-gen-intel-10th.1669/)
reports ARC TAP `200024B1`, device value `66`, revision `1`, ID2 `02202445`,
flash at zero with length `048000` (288 KiB), and a separate 2 KiB EEPROM.
Those are observations from another programmer, not a verified Spark identity
allowlist or proof of the contents/address decoding of `040000..047FFF`.

[MEC1618/MEC1618i DS00002339A](https://ww1.microchip.com/downloads/en/DeviceDoc/00002339A.pdf)
documents the controller at `FF3800`, data/address/command/status/configuration
at `FF3900/04/08/0C/10`, 32-bit programming and 2 KiB main-flash erase pages.
Configuration bit 8 selects a separate EEPROM-emulation array. Chapter 13
distinguishes normal array erase from emergency erase; chapter 41 distinguishes
the boundary-scan TAP from ARC debug. Address-register bit 18 is explicitly
unused on MEC1618 (page 277). Thus this older manual does not establish access
above 256 KiB on MEC1653/MEC1663 or the placement of their protected tail pages.
Similarly, a generic ARC debug TAP ID is insufficient to identify these models.

Downloaded manual SHA-256 values:

| Document | SHA-256 |
| --- | --- |
| MEC1618/MEC1618i, DS00002339A | `ab0f34db10d56707c5f8a080a8c71b4e86bc455efcf4aaf5e85ca21ce42c23f2` |
| [MEC1609, DS00002485A](https://ww1.microchip.com/downloads/en/DeviceDoc/00002485A.pdf) | `fdd0e6f41de19ee4db19065de5f7cea0ae5e5a16e33222b753af5c4e34972245` |
| [MEC1632, DS00001592B](https://ww1.microchip.com/downloads/en/DeviceDoc/00001592B.pdf) | `39a4fe4fedf04c9d88cf23c134e0b2a0d4b0207ea4a5c2168890097765195dcf` |

The newer [mec16xx-util](https://github.com/zuernerd/mec16xx-util/tree/2832b34b17f7797fb704670e416f853cc0ca604e)
reports testing on MEC1641. Its ability to request a 288 KiB read is not a
physical validation of that extent on MEC1653 or MEC1663.

### Official Lenovo package inspection

The official [T490/T590/P53s/P43s package](https://support.lenovo.com/us/en/solutions/ds539061),
[N2IUJ40W](https://download.lenovo.com/pccbbs/mobiles/n2iuj40w.exe), was downloaded
and extracted with the existing local innoextract tool. No updater was run.
Installer SHA-256:
`840088931c980438650b3ef7880d8e9da51bf909f6322de80e73d6a8daa341f3`.

Each inspected FL2 consists of a 32-byte `_EC` container header followed by
262144 bytes. W/P directories contain identical copies for each image below.

| EC version | FL2 SHA-256 | Payload SHA-256, excluding the 32-byte header |
| --- | --- | --- |
| N2IHT44W | `136b63245a196665d6655f3b4098f0d10530e5cd0da20d42179b7496fdc585a3` | `1af76e1919ea4b23f592b26d7d4672b7a4eeff120d1ec716fb89232afbfeea8b` |
| N2RHT12W | `61845b5700f6059871b8cf40665067260f2c55c8ea36bc7a39413e3f1c7ea99e` | `54febe08ac5d53afcf964bcb391381f6863785e0802c7d00719d26a08ac50410` |

This establishes the lengths of those update payloads. It does not establish
total silicon flash capacity, the nature of the reported additional 32 KiB,
or a chip-wide rule for firmware boundaries. No board allowlist or fixed
geometry was inferred from these files. Proprietary firmware remains in the
ignored local research directory and is not included in test fixtures.

### MEC1653 naming and evidence still needed

The [Airbus/Black Hat 2019 research](https://airbus-seclab.github.io/embedded_controller/BH2019-Slides-Breaking_Through_Another_Side_Bypassing_Firmware_Security_Boundaries_from_Embedded_Controller-matrosov-gazet.pdf)
identifies an ARC625D MEC1653 in the ThinkPad P50. This is distinct from the
ARM devices in [Microchip MEC16xx DFP 1.1.6](https://packs.download.microchip.com/Microchip.MEC16xx_DFP.1.1.6.atpack):
`mec165x/edc/MEC1653_Y0_LJ.PIC` and
`mec165xB/edc/MEC1653B_B0_SZ.PIC`. Their masked DeviceIDSector values are
`002D6700` and `002D6400`, respectively. They do not describe the classic ARC
controller. Archive SHA-256:
`6aa253fa18c90d7060404568e7aa995083d18f47be9884b2e9869a5cab73eeae`.

The remaining evidence must establish, for each exact silicon variant:

- The model/revision identity and how it is read through the selected TAP.
- The complete main-flash address range, including the decoding above
  `03FFFF`, erase-page geometry and protected-page locations.
- Which contents are EC firmware and which must be preserved, without relying
  on a particular laptop model or the length of one vendor update file.
- Normal erase/program sequences for that variant, including access failures
  that must stop before any partial destructive operation.

Exact programming documentation or controlled measurements on identified parts
can resolve these questions. A larger dump alone cannot distinguish real extra
flash from aliases, padding or separately mapped storage. Mock tests based on
an assumed layout cannot validate that assumption. This investigation performed
source/manual comparisons and local package inspection, with no physical EC
read, write or erase.
