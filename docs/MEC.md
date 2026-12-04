# Microchip MEC flash engine

`app/mec_models.py` identifies each model with an explicit device/sub-ID
allowlist. `app/mec.py` implements the host protocol. `firmware/mec.c` controls
QMSPI through the existing `swd.c` ARM SW-DP/AHB-AP transport. It neither
downloads a loader into target RAM nor invokes a vendor/debug application.
The selectable models and available operations are listed in the [README](../README.md).

## Connection and memory selection

The application catalog contains MEC1527 and MEC1727 only. The operator selects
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

This engine uses existing board SPI pin routing. A responding supported flash
must be attached to the selected QMSPI CS. MAF flash reached through the host
and active autonomous SAF ownership are unavailable through this path. CPU
halt alone does not establish exclusive flash ownership; the BIOS host must
also be stopped. No debug-lock, OTP or pinmux override is attempted.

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
have a 30-second budget, hardware polls have shorter bounded timeouts, and
idle sessions close after 30 seconds. Cleanup gets a separate 1.5-second
budget and releases Pico GPIOs even if the target has stopped responding.
After a mutation or fault, cleanup keeps the core halted and watchdog off;
the operator must power-cycle after restoring the image.

## USB commands

All commands support the existing tagged request/reply framing.

```text
MECOPEN model swdio swclk cs offset_hex size_hex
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
