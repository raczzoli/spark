# Spark

**EC Programmer + PD Controller + BIOS Utils + Battery Analyzer. One Windows application.**

Spark combines laptop EC programming, PD controller flash access and SMBus smart
battery diagnostics through the same USB interface and combined Pico firmware.
The separate **BIOS Utils** workspace provides local firmware-file tools without
a connected Pico. Choose the workspace for the task; device operations have
their own wiring and controls.

![Spark connections: ITE EC and PD Controller use GP3 for SDA and GP2 for SCL; Battery Analyzer uses GP7 for DATA and GP9 for CLOCK. All use common ground. Battery B+ stays disconnected from Pico.](docs/images/spark-connections.svg)

| EC Programmer | PD Controller | Battery Analyzer |
| --- | --- | --- |
| Identify supported ITE, ENE, Microchip MEC and Nuvoton NPCX controllers | TI, Infineon/Cypress and STMicroelectronics PD controllers | Read standard SBS battery information |
| Read, erase and write supported EC flash | Read, erase and write external SPI, CCG firmware regions or ST configuration NVM | View voltage, current, temperature, charge and capacities |
| Verify the complete written image | Verify the complete written image and erased contents | Plot live readings and save PDF, CSV or JSON reports |
| Model-specific ENE wiring diagrams | Model selection, configurable GPIOs and automatic host-address discovery | Search connector references and see their Pico connections |
| Stage progress, saved backups and operation log | Stage progress, saved backups and operation log | Controller status and cell voltages where supported |

[Download Spark 0.9.0](https://github.com/raczzoli/spark/releases/tag/v0.9.0) · [Choose Pico firmware](docs/BOARD_FIRMWARES.md) ·
[EC wiring guide](docs/HARDWARE.md) · [Battery guide](docs/BATTERIES.md)

Version 0.9.0 adds **BIOS Utils / BIOS Extractor**, with visible downloads for each
region and ZIP export. Spark remains portable; Pico firmware is unchanged.

Version 0.8.0 added **MEC1503** with automatic EC image detection and
**MEC1663** with a fixed 256 KiB ARC/JTAG profile. Both provide Read, Write,
Erase and verification in the same Pico firmware. No laptop model, flash
offset or external programming utility is required.

## Get started

1. Download and extract the repository using **Code > Download ZIP**.
2. Run **[release/app/Spark.exe](release/app/Spark.exe)**. No Python installation is needed.
3. Hold **BOOTSEL** while connecting Pico, then copy the UF2 matching the exact
   board from **[release/pico-firmwares](release/pico-firmwares)** to its USB drive.
4. Reconnect normally and wait for **Interface: COMx — Pico… | Connected**.
   Spark detects the interface at startup and when it is plugged in.
5. Choose **EC Programmer**, **PD Controller**, **BIOS Utils** or **Battery Analyzer**.
   BIOS Utils works without hardware; the other tools use the wiring below.

The same supplied UF2 supports all three tools; changing workspaces does not require
reflashing Pico. Use one target at a time and disconnect power before changing
the wiring. Use the GPIO numbers shown in Spark rather than a board's printed
I²C function labels. GPIO signals use **3.3 V logic**.

The current application and all ten firmware variants are included in
**[release/](release)**. [GitHub Releases](https://github.com/raczzoli/spark/releases)
also contains versioned archives; check their version before using an older package.

On each launch, Spark checks GitHub Releases in the background. When a newer
stable version has a downloadable package, **Download ZIP** opens that archive
in your browser; **Later** dismisses the notice until the next launch. Close
Spark when ready, extract the new archive and run its `Spark.exe`. Updates do
not replace the running application or flash Pico automatically. The notice
waits until device operations and battery monitoring have stopped. Offline
startup, network errors and GitHub rate limits do not block the application.

## BIOS Utils

Open a BIOS file in **BIOS Extractor** to list identified regions such as BIOS,
EC, USB-PD and Intel ME. No Pico connection is needed.

- **Download BIN**: visible button on each row, in the last column.
- **Component BIN**: saves a partial EC/PD component, not a complete chip image.
- **Export all ZIP**: saves regions and available EC/PD flash images together.
- **Build with chip dump**: reconstructs supported components using a complete dump from the same board.

Only recognized regions appear. [Supported formats and limitations](docs/BIOS_EXTRACTOR.md) and
[Results from 300 BIOS files](docs/BIOS_CORPUS_REPORT.txt).

## EC Programmer

### Supported controllers

The names below match the **Manufacturer** and **Model / Family** selectors in
the EC workspace.

| Manufacturer | Model / family | Operations |
| --- | --- | --- |
| ITE | IT51xx | Read, Write, Erase |
| ITE | IT55xx | Read, Write, Erase |
| ITE | IT8xxx | Read, Write, Erase |
| ENE | KB9012QF | Read, Write, Erase |
| ENE | KB9022Q | Read, Write, Erase |
| ENE | KB9028Q | Read, Write, Erase |
| ENE | KB902FQ C | Read, Write, Erase — 128 KiB |
| ENE | KB9052QD | Read, Write, Erase |
| ENE | KB9052QE (E0/0B) | Read, Write, Erase — 128 KiB |
| ENE | KB9548QF2 (A0/07) | Read, Write, Erase — 160 KiB |
| Microchip | MEC1503 (automatically detected PHCM v1 EC images) | Read, Write, Erase |
| Microchip | MEC1527 (512 KiB integrated flash) | Read, Write, Erase |
| Microchip | MEC1663 (256 KiB internal flash, JTAG) | Read, Write, Erase |
| Microchip | MEC1727 (512 KiB integrated flash) | Read, Write, Erase |
| Nuvoton | NPCX4M8F, NPCX7 and NPCX9 models listed below | Read, Write, Erase |

KB9052QE E0/0B identification was reported from the user target. The profile
uses the KB9052Q wiring reference and 128 KiB range; capacity and physical
erase/write have not been validated on this revision.
A physical diagnostic found PXCFG clearing after four seconds while WDTCFG
remained 83, even without flash reads. The QE entry sequence now disables
the watchdog using FE80=48 and verifies its reset/interrupt enables are clear.
The 500 kHz entry trial was below ENE's documented 1–8 MHz activation range;
the configured SPI rate remains 2 MHz. No physical EC erase/program was issued.
At that validation stage, all 272 automated tests passed, including simulated watchdog reset, ignored
watchdog-disable writes, session diagnostics, exact single-pass command counts
for every ENE model and one READ command per flash byte in every ENE signature.
Earlier physical read validation on QE E0/0B: after six seconds idle with the CPU
held in reset, both complete 128 KiB read passes matched, including each
page's forward/reverse check. SHA-256:
`1edd40be48e7e1a0bad7029ce2ad84223fe7768834ec7cdedbf6faef69d453cd`.
Current single-pass validation on the same QE target: 131,072 bytes read in
1,024 page requests, progress ending at 128/128 KiB, in 74 seconds. The result
matched the previously saved dump above; comparison did not reread the EC.

ITE operations use the detected flash command set: 8315 eFlash uses AAI
programming and 1 KiB sector erase; KGD eFlash uses page programming and
4 KiB sector erase. IT51xx/IT55xx use the v2 command path. Select the target's
flash size from 64, 128, 192, 256, 384, 512 or 1024 KiB. Write verifies the
complete image after programming. See [ITE protocol details](docs/ITE.md).

### Microchip MEC through SWD

Select **Microchip**, choose the model, and connect. **Size** is detected for
MEC1503 and fixed at 512 KiB for MEC1527/MEC1727. Write includes erase and complete readback verification. The application
selects the flash layout automatically; there are no chip-select or offset inputs.

| Model | Device ID | Accepted sub-IDs | Image range | Operations |
| --- | --- | --- | --- | --- |
| MEC1503 | 0020 | 14 | One or two PHCM v1 EC images; addresses and lengths detected | Read, Write, Erase, verification |
| MEC1527 | 0023 | 73, 74 | SST25PF040C, 512 KiB | Read, Write, Erase, verification |
| MEC1727 | 0022 | 74, 77 | SST25PF040C, 512 KiB | Read, Write, Erase, verification |

**MEC1503:** the Pico locates one or two images using CRC-checked Microchip boot
tags and PHCM v1 headers. The chip engine has no laptop-model or OEM-version
allowlist. Image addresses, payload offsets and lengths come from the metadata;
the user enters no offsets or sizes. Read saves the declared headers, firmware
and authentication trailers in tag order, preserving differences between copies.
Each image is rounded up to 4 KiB in the backup; gaps and alignment padding are
represented as FF without exposing other flash data. Write accepts:

- A backup produced by Read, or one raw PHCM v1 image.
- A supported Lenovo EC capsule (`firmware.bin`), through a separate file adapter.
- A flash dump with valid boot tags and PHCM v1 images; only the declared EC
  images are extracted. There is no whole-BIOS programming mode.

A single input image is copied to both detected locations only when its geometry
matches both. Two input images retain their differences. Writes must match the
detected payload locations, lengths and encryption format; changing the storage
layout is not supported. Existing 256 KiB N32 images and 512 KiB two-image backups
remain importable; their declared contents produce a 456 KiB backup in this format.

Erase clears firmware and authentication trailers while retaining boot headers,
so reconnection and restoration do not require a board-specific recovery rule.
Boot tags, gaps and surrounding BIOS contents are preserved. Boundary sectors
use read-modify-erase-restore with full-sector verification; power must remain
stable until restoration completes.

Discovery uses boot tags at the start of accessible flash devices. Unknown,
ambiguous or erased headers stop automatic discovery. Auxiliary EC data or
secondary images not described by these boot headers cannot be located from
this metadata alone and are outside the operations. MEC1723 is not included.
File checks validate structure and bounds, not firmware compatibility with the
board or cryptographic signatures. A target enforcing signed firmware may
reject modified images.

MEC1503 uses the board's configured SAF flash portal when SAF is enabled, or
direct QMSPI when it is disabled. The portal retains the board's flash configuration
and access restrictions. Direct access accepts the documented Winbond IDs, with
four-byte commands for 32/64 MiB devices. SWD must be accessible, flash writable,
and the laptop host stopped. MAF access through a running host, debug unlocking,
flash unprotection and OTP programming are not implemented.

**MEC1527/MEC1727:** the application checks the selected EC identity, SST25PF040C JEDEC `620613`,
512 KiB capacity and the complete flash range. Supply a complete 512 KiB image,
including its boot metadata. Read, Write and Erase cover the entire integrated flash.

The existing board/Boot ROM SPI routing must provide access to the integrated
flash. The engine does not change or independently verify that pin routing.
For these two integrated-flash profiles, active eSPI SAF ownership, ongoing SPI transfers and occupied FIFOs stop the
connection. Flash write protection blocks Write and Erase; automatic unprotection,
EEPROM, OTP and security-register programming are outside these operations.

Pico defaults are **GP3 SWDIO**, **GP2 SWCLK** and common **GND**. Select the
GPIOs in the application and confirm the target's signal levels. Power the EC
from its motherboard. After erase/write, or a failed flash operation, the core
stays halted; restore the image and power-cycle the board.

The same Pico firmware contains ITE, ENE, NPCX and MEC operations. OpenOCD,
MPLAB and additional runtime packages are not required. Protocol details,
register references and the Microchip data sheets are linked in
[MEC implementation](docs/MEC.md).

MEC1503 validation includes independent native simulations of the SAF portal,
SRAM transfers, SPI commands, full read/erase/write/verify, region preservation,
reconnection after Erase, protection/error handling and GUI file selection.
The image parser was checked against synthetic images from Microchip's official
generator (including variable payload offsets and encryption), official Lenovo
N32HT52W/N32HT53W capsules and the supplied NM-D341 dump. Physical MEC1503 testing has not been
performed; board SWD availability, configured flash access and electrical operation
still need confirmation on hardware.

### Microchip MEC1663 through JTAG

Select **Microchip → MEC1663**. Size is fixed at **256 KiB**. Read saves the
complete image; Write erases, programs and verifies every byte; Erase clears
and verifies the flash. EEPROM is preserved. These operations use the same
combined Pico firmware, with no Glasgow, OpenOCD or additional runtime packages.

The selectable GPIOs default to **GP3 TMS, GP2 TCK, GP4 TDI and GP5 TDO**.
An optional **nTRST** GPIO is driven high while connected; choose None when the
board already provides its inactive level. The target must expose the ARC debug
TAP. The driver checks the ARC architecture and records the actual silicon
ID/revision; selection supplies the model, not an automatic package identification.
Read protection stops access; write protection blocks mutations. After flash
changes or an operation fault, the core remains halted for a board power cycle.

The 256 KiB geometry is the explicitly selected implementation assumption,
consistent with Glasgow's profile and the inspected Lenovo update payloads.
Reports of 288 KiB remain unresolved and do not change this profile. Page erase
does not address bytes beyond 256 KiB. Software validation covers the full
read/erase/write/verify cycle, GPIO/TAP sequencing, protection, failures,
reconnection and isolation from other tools. Physical MEC1663 testing has not
been performed. See [implementation and research](docs/MEC.md#mec1663-arcjtag-engine).

MEC1653 is not included. Classic ARC MEC1653 and the newer ARM MEC1653/MEC1653B
require distinct profiles; the MEC1663 geometry is not applied to those parts.

### Nuvoton NPCX through SWD

Select **Nuvoton** and the model in EC Programmer, then connect. **Size** is
detected from the flash JEDEC ID and cannot be entered manually. Read makes
one pass; Write erases, programs and verifies the entire detected flash.
Erase reports completion of the sector erase commands. These operations use the combined Pico
firmware without OpenOCD, Debugprobe or additional runtime packages.

| Model / family selector | Required generation / device ID | Flash capacity | Operations |
| --- | --- | --- | --- |
| NPCX4M8F | 0A / 23 | 1024 KiB | Read, Write, Erase, verification |
| NPCX796FB / NPCX7M6FB | 07 / 21 | 1024 KiB | Read, Write, Erase, verification |
| NPCX796FC / NPCX7M6FC | 07 / 29 | 512 KiB | Read, Write, Erase, verification |
| NPCX797FC / NPCX7M7FC | 07 / 20 | 512 KiB | Read, Write, Erase, verification |
| NPCX993F / NPCX9M3F | 09 / 25 | 512 KiB | Read, Write, Erase, verification |
| NPCX996F / NPCX9M6F | 09 / 21 | 512 KiB | Read, Write, Erase, verification |
| NPCX997KAABX | NPCX9 generation check; see identity rules below | Detected: 256, 512 or 1024 KiB | Read, Write, Erase, verification |
| NPCX9M7F | 09 / 22 | 1024 KiB | Read, Write, Erase, verification |

For **NPCX997KAABX**, the exact package DEVICE_ID mapping is not published.
The profile uses the NPCX9 FIU/CS1 path and checks vendor `20`, generation `09`,
Cortex-M4 and a device ID other than `00` or `FF`. It displays the actual
SOC/JEDEC identifiers and accepts flash IDs `EF4012`, `EF4013` and `EF4014`.
This check identifies the compatible generation and flash; it cannot establish
the printed package marking. Unknown flash IDs stop connection.

All profiles require accessible SWD. Locked debug, physical reset entry,
JTAG-only access, OTP/security programming and automatic flash unprotection
are outside these operations. Protected flash remains readable; Write and
Erase are disabled. After erase/write, or a failed flash operation, the core
stays halted; restore the image and power-cycle the board.

Pico defaults are **GP3 SWDIO**, **GP2 SWCLK** and common **GND**; GPIOs are
selectable. Power the EC from its motherboard and confirm the target signal
levels and connection points. Model identities, register references and
protocol details are in [NPCX implementation](docs/NPCX.md).

### Connect an ITE EC

| Pico default | Target board |
| --- | --- |
| **GP3** | EC **SDA** |
| **GP2** | EC **SCL** |
| **GND** | Board **GND** |

Confirm the target signals from the board's schematic or netlist. The EC is
powered by its board. SDA/SCL GPIOs can be changed in the EC workspace; use an
adjacent pair for the implemented DBGR waveform.

ITE uses the same GPIO pair as ENE CLK/DI: **GP2 is SCL**, **GP3 is SDA**.
See the [ITE wiring guide](docs/HARDWARE.md) for the electrical setup.

### Connect an ENE EC

Select the exact model, then use **View wiring diagram** for its EC pin numbers
and pin-1 orientation. The exposed LQFP-128 models use:

| Pico | ENE signal | Physical EC pin |
| --- | --- | --- |
| **GP4** | EDI DO / KSI7 | **62** |
| **GP5** | EDI CS / KSI4 | **59** |
| **GP2** | EDI CLK / KSI5 | **60** |
| **GP3** | EDI DI / KSI6 | **61** |
| **GND** | Board ground | Board ground |
| Board ground | KSO3 programming strap | **42** |

Ground KSO3 before powering the target. These are **chip pin numbers**, not
keyboard connector positions. See [ENE model pinouts](docs/ENE_PINOUTS.md) and
[protocol and validation notes](docs/ENE.md) before wiring.

### Read, write or erase

1. Select **Manufacturer** and **Model / Family**.
2. For ITE, choose the GPIOs and flash **Size**. For ENE, Size is filled from
   the selected model. For Nuvoton and MEC1503/MEC1527/MEC1727, choose SWDIO/SWCLK GPIOs.
   Nuvoton and MEC1503 Size is detected during connection; MEC1527/MEC1727 use 512 KiB.
   For MEC1663, choose the JTAG GPIOs; Size is fixed at 256 KiB.
3. Click **Connect to EC** and follow any power-cycle prompt.
4. Choose **Read**, **Write** or **Erase**. Write erases, programs and verifies
   the complete image; it does not create an automatic backup.

Read performs one pass over the selected range for every EC model. ENE pages
are read once in firmware, with no automatic page replay or second full pass.
Progress counts the selected image size. Repeat Read manually to obtain
another dump for comparison. Write still verifies the complete programmed image.
Read opens a save dialog. Canceling it keeps the backup in memory until you
choose **Save…** or **Discard**. Progress shows the current stage, transferred
whole KiB and elapsed time. The compact EC log remains visible, and **Open folder**
locates a saved backup.

## PD Controller

The **PD Controller** tab reads, writes and erases controller memory through I²C:
TI external SPI flash, CCG internal firmware regions, and STUSB4500/4700/4710
configuration NVM. Connect Pico to the
controller's host SDA/SCL pins. External SPI stays connected to its controller.

| Pico default | Target signal |
| --- | --- |
| **GP3** | Host-interface **SDA** |
| **GP2** | Host-interface **SCL** |
| **GND** | Board **GND** |

Power the target separately and confirm its host-interface pinout, bus pull-ups
and 3.3 V logic. The SDA/SCL GPIOs are selectable in the PD workspace.

1. Choose the exact **Model** from the **Select model** field.
2. For external SPI, locate the flash on the target board and determine its capacity
   from its marking or datasheet. Select that capacity in **Size**, beside SDA/SCL.
   Internal-memory models display their documented capacity with editing disabled.
3. Click **Connect to PD**. Spark discovers the I²C address automatically and
   displays the controller's firmware version.
4. Choose **Read**, **Write** or **Erase**.

For external SPI, **Size** starts empty and remains editable. Capacity can vary
between boards using the same PD controller, so Spark does not preselect it from
the model, previous settings or backups. Changing the model, wiring or USB
connection clears the selection; identifying a different controller also clears
it. The current TI host interface does not expose automatic flash-capacity
detection.

- **Read** reads the selected memory region and opens a save
  dialog. Canceling the dialog retains the image until **Save…** or **Discard**.
  Existing backup files are never overwritten.
- **Write** for TI/ST accepts a complete binary image matching the selected capacity,
  erases that range, programs the image and verifies every byte. Use a full SPI
  image including its headers, rather than a patch bundle intended for RAM loading.
- **Erase** for TI/ST erases the selected range and reads it back to verify that every byte
  is `FF`. It does not restart the PD controller.

Save a backup before Write or Erase; these operations do not automatically save
one. Each saved read includes a `.pd.json` file with the controller identity,
selected size and image checksum. Progress shows the operation stage, transferred
whole KiB (bytes for small NVM images) and elapsed time; **Open folder** locates the saved image.

CCG HPI reads save the firmware region after the bootloader and record its actual
flash offset and length in the backup metadata. Write accepts this region dump or
a full-flash binary whose bootloader portion is excluded. It validates CY/IF
firmware metadata and checksums, enters the HPI bootloader, clears the firmware
region, programs firmware bodies before committing metadata, and verifies readback
and controller firmware validation. Controller-generated boot-sequence counters are
checked against their documented values; other bytes must match. Erase invalidates
metadata and clears firmware rows to zero while preserving the bootloader.
Sequence counters maintained by the controller can remain nonzero.

CCG remains in bootloader mode afterwards; power-cycle after restoring firmware
to start the application. The board must expose a separate HPI bootloader with
access to the selected region. CCG6DF hybrid secondary-base layouts, signed-update
restrictions, protected bootloader/SROM replacement and SWD programming are not
handled by this path. A rejected bootloader request stops before erase.

STUSB4500/4700/4710 operations access their fixed 40-byte customer configuration NVM. This is
configuration data, not executable firmware. Write erases, programs all five
sectors and verifies every byte; power-cycle the controller afterwards to reload
the configuration. Binary images must contain exactly 40 bytes.

Keep target power connected through programming and verification. Only one
workspace can own Pico at a time, and unsaved EC or PD reads must be saved or
discarded before switching tools. Internal ROM extraction and RAM patch loading
are not provided. See [PD protocols and memory regions](docs/PD.md) for source
documentation and operation boundaries.

## Battery Analyzer

### Connect a smart battery

1. Open **Battery Analyzer** and type the battery model or part number in the
   searchable **Battery** selector.
2. Choose the matching connector reference. Spark shows every listed contact,
   the connector orientation and which contacts connect to Pico. Unknown
   contacts remain marked **?**.
3. Confirm the connector view and connect the identified signals:

| Battery signal | Pico default |
| --- | --- |
| **DATA / D / SDA** | **GP7** |
| **CLOCK / C / SCL** | **GP9** |
| **B− / GND** | **GND** |
| **B+** | **Leave disconnected from Pico** |
| Present, temperature or other contacts | Follow that exact model's reference |

The battery's connector positions vary by model. The table maps **signals to
GPIOs**, not connector pin numbers. Present/enable contacts are linked to ground
only when documented for that exact reference. GPIOs can be changed under
**Controller > Advanced**.

Pico is the communication interface; it does not charge or discharge the pack.
Use suitable pull-ups to **3.3 V**, short leads and the confirmed connector
pinout. The [battery connection guide](docs/BATTERIES.md#connect-and-read) covers
the electrical setup and interpreting missing readings.

### Read and diagnose

Click **Read battery**, then choose a section:

| Section | What it shows |
| --- | --- |
| **General info** | Identity, voltage, charge, capacities, temperature and cycles where reported; operational status and individual cells when supported |
| **Measurements** | Voltage, current, temperature and charge graphs; **Live readings** and **Stop** |
| **Controller** | Detected controller, available protection/cell checks and supported service operations; connection settings and raw data under **Advanced** |

**Save report** exports PDF, JSON or CSV after a read. Live capture updates every
three seconds and stops when you change a main or battery tab. The voltage graph
follows the displayed values with **2 V below the minimum and 2 V above the maximum**.

The catalog contains **3,840 entries**: **129 connector references** and **3,711
model/part-number identities without a pinout**, with **7,824 distinct searchable
codes** after normalizing punctuation. **103** references identify DATA, CLOCK
and GND; some pinouts remain partial. Models without wiring show **Pinout unavailable**
and no invented contacts or GPIO assignments. A catalog entry does not guarantee
controller-specific diagnostics or unlock support. A battery
absent from the catalog can still be read if it supports SBS and its wiring is
independently confirmed.

The compact brand selector includes the 31 brands observed in NLBA 5.2.4 and
other catalog manufacturers, including brands with no imported models yet.
It filters the model dropdown and alias search; All brands searches the entire catalog.

### Unlock and controller access

**Battery lockout and Seal/Unseal are separate states.** Standard SBS readings
do not provide a universal unlock command.

| Controller profile | Current support |
| --- | --- |
| Standard SBS | Basic measurements and battery information; no controller-specific unlock |
| LGC AC14B8K, ID `4555`, firmware `0003` | Verified read-only diagnostics, operational status and cell voltages; no unlock implementation |
| Asus C41N1906-1, live identity `AS1GWDF3KC / FX50658`, ID `4556`, firmware `0008` | Automatic identification, protection status and four cell voltages; latch recovery and service access are not implemented |
| TI bq40z50-R3, ID `4500`, firmware `03xx` | Seal/Unseal/Full access and PF recovery using the battery's keys when required |

**Unlock battery** is available only for a supported, confirmed PF lockout.
The **Locked** display also covers active safety protections that block battery
operation. Reports retain the exact protection state, cause and raw registers;
the shared label does not enable an unsupported reset procedure.
Missing diagnostics stay **Unknown**. See [controller support and recovery
limits](docs/BATTERIES.md#battery-lockout-and-controller-memory-access) for details.

On 2026-11-16 the connected C41N1906-1 returned device `4556`, firmware
`45560008000E0003850200`, OperationStatus `00006B81`, SafetyStatus `00000800`
and PFStatus `00000000`, with verified PEC. The diagnostic compatibility profile
uses the TI BQ40 status layout: ASCDL indicates a latched discharge short-circuit
protection, while PF is clear. Cell registers returned 4026/4025/4025/4025 mV.
These were direct SMBus reads; no reset, key attempt, configuration write,
charge/discharge test or successful recovery was performed. The existing
bq40z50-R3 PF reset is not used for this device. Eighty battery/controller/status/UI
tests passed for this change; UI tests use temporary settings.

Further recovery investigation on 2026-11-16 found a
[firsthand BQ40Z556 repair case with the same SafetyStatus `00000800`](https://www.laptopu.ro/community/laptop-battery-chip-reset-and-repair/asus-as1gsuc3kc-bq40z556-unlock/paged/2/).
The owner reports success after Unseal followed by Device Reset `0x0041`;
this is evidence for a recovery candidate, not verification on C41N1906-1.
[TI's BQ40Z50 manual](https://www.ti.com/lit/ug/sluua43a/sluua43a.pdf)
documents the default unseal pair and excludes Device Reset from sealed-mode
commands. Under the owner's authorization, one default TI unseal pair was
sent to the connected `4556 / 0008` battery. The controller remained Sealed;
OperationStatus stayed `00006B81`, SafetyStatus `00000800`, PFStatus `00000000`.
No retry, full-access attempt, reset, FET forcing or configuration write followed.
Recovery remains unavailable pending a working pack-specific unseal method and
validation of the reset procedure. No successful recovery is claimed.

An additional authorized investigation compared the documented
[BQ40Z50 two-word security protocol](https://www.ti.com/lit/ug/sluua43a/sluua43a.pdf)
with the different SHA-1/HMAC Unseal protocol in TI's
[BQ30Z50/55-R1 manual, SLUU852A](https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/399/BQ30Z50,55-R1_TechRef.pdf).
The exact security mechanism of OEM `4556 / 0008` remains unconfirmed.
A read-only timing proxy (40 cycles, two SBS reads plus a controller status
query per cycle) averaged 0.2183 seconds per cycle. At that proxy rate, an
exhaustive 32-bit search would take about 29.7 years; this is not a measured
key-attempt rate or a firmware speed limit.
Thirty-one one-bit variations of the documented TI default key pair were
then physically tried, excluding candidate words below `0x0100` and waiting
4.2 seconds between pairs. None changed the controller from Sealed;
OperationStatus, SafetyStatus and PFStatus remained `00006B81`, `00000800`
and `00000000`. No reset, full-access attempt, FET-forcing or configuration
write was performed. This small heuristic search neither exhausts the key
space nor establishes that the OEM firmware uses the two-word protocol.

Twelve further first-word observations (four previously tried prefixes, three
rounds) all received ACK and returned unchanged ManufacturerData and
ManufacturerAccess `6B81`. No useful prefix distinction was observed in this
set. USB timing cannot resolve internal processing or clock stretching, and no
known correct OEM first word was available as a positive control.
Further static NLBA analysis also corrected the initial transport-only inference:
the BQ40Z50 service class calls an HTTP request path and processes its FU reply.
The earlier serial control bytes do not establish where the complete Unseal
algorithm or battery key resides. No server request, license operation, additional
full key-pair attempt or battery reset was performed in this follow-up. No key
or functioning independent Unseal procedure has been recovered.

On 2026-11-27 a connected Asus B31N1726 was physically identified as
`AS3GTSD3KB / FX50442 / PYC0`, serial `0x1693`, controller `4556`, firmware
`4556023100350204750200` (2.31), using GP7/GP9 and verified PEC. Its
OperationStatus was `00000387`, SafetyStatus and PFStatus were both zero,
and the three cell readings were 3693/3693/3687 mV. The BQ40-compatible
status interpretation reported Sealed with both charge and discharge FETs on;
no protection lockout was observed in those registers. No physical
charge/discharge test was performed.

Under the owner's explicit authorization, the three candidate pairs recovered
or corroborated in the supplied EEPROM collection (`0414/3672`, `1627/1936`,
`2C22/284B`) were each tried once using the documented TI two-word Unseal
sequence as an OEM compatibility hypothesis. Each pair took about 0.104 s,
with a 4.2 s wait before each attempt. All six writes were acknowledged, but
three status polls after each pair and the final snapshot still showed Sealed,
OperationStatus `00000387`, and zero SafetyStatus/PFStatus. Final SBS words,
identity strings and cell readings matched the pre-test snapshot. No Full
Access attempt, reset, PF clear, FET forcing, configuration write or firmware
operation was performed. COM9 was closed with acknowledged SMBus cleanup.
This result does not establish the OEM security protocol or a working key for
`4556 / 0231`; no new application service support is claimed. The two supplied
B31N1726-style dumps store `AS1GUCD3KB / FX50442 / PYI0`, whereas the connected
pack reports a different manufacturer and chemistry. The live evidence is
recorded in `build/B31N1726-unseal-test.json` and in the physical follow-up
section of `devtools/battery_eeprom_analysis.json`.

## Supported Pico boards

- **Raspberry Pi:** Pico, Pico W, Pico 2 and Pico 2 W. Header-equipped variants
  use the corresponding base-board firmware.
- **Waveshare:** RP2040-Zero, RP2350-Zero, RP2350-Tiny and RP2350-USB-A.
- **Seeed Studio:** XIAO RP2040 and XIAO RP2350.

Choose the exact UF2 in the [board-to-firmware map](docs/BOARD_FIRMWARES.md).
All three workspaces use USB CDC with the standard Windows serial driver. On the
Waveshare RP2350-USB-A, connect the PC through **USB-C**. Board-specific photos
and printed pin labels do not replace the GPIO mapping for the selected task.

## Testing and feedback

Release **0.8.2** (2026-12-09): application build `e56f24f6585e` passed
**488 automated tests**, packaged Windows startup with isolated settings, and
all 27 distribution checksum checks. The update notice has a wider layout.
All 16 files in `release/pico-firmwares/` remain byte-for-byte unchanged from
firmware build `e63e7a6f4b5b`. No physical device test or firmware upload was
performed for this application-only release.

Release **0.8.1** (2026-12-09): application build `c1ff0960b09e` passed
**488 automated tests** from the release source snapshot, packaged Windows
startup with isolated settings, and all 27 distribution checksum checks.
The ten Pico UF2 images and their accompanying files are unchanged from
firmware build `e63e7a6f4b5b`; no physical device test or firmware upload was
performed for this application-only release.

Startup update notification (2026-12-09): application build `5233038e2e88`
passed **488 automated tests**, including 19 update checks covering version
selection, local HTTP responses, timeouts, dismissal, browser handoff and
startup/shutdown. A live HTTPS lookup resolved the published `v0.8.0` ZIP.
The newer-version notice was previewed on Windows with temporary settings;
download-button tests used a simulated release and intercepted browser calls.
Packaged application startup and all 27 distribution checksums passed.
All 16 files in `release/pico-firmwares/`, including the ten UF2 images, were
retained byte-for-byte from firmware build `e63e7a6f4b5b`. No physical device
test or firmware upload was performed for this application-only change.

Local rollback (2026-12-09): at the user's request, the ITE implementation,
host transport/session code and associated tests were restored to Spark 0.8.0
commit `d400cf3`, before the watchdog investigation. The additional Power
watchdog handling for IT55xx and IT8987, adaptive 32-byte transfers and related
watchdog/session changes have been removed. The original DBGR entry, watchdog
handling and fast flash paths are restored. Unrelated battery work is retained.
Previous watchdog-specific physical measurements apply to the reverted builds,
not this rollback. No physical EC test or Pico upload was performed for this
rollback; only COM1 was present.
Build `e63e7a6f4b5b` passed all **469 automated tests**, all ten UF2 builds and
metadata checks, the 27-file checksum manifest and packaged application startup
with temporary settings. At that point, all tracked application, firmware and
test sources matched the baseline commit. The rebuilt app and firmware files are in
`release/app/` and `release/pico-firmwares/`.

Release **0.8.0** (2026-12-04): **469 automated tests passed on Windows**.
All ten firmware builds, UF2 metadata checks and packaged application startup
passed. The current application and firmware build IDs are recorded separately in
[release/build-info.json](release/build-info.json).

New MEC coverage includes full 256 KiB MEC1663 read/erase/write/verify cycles,
PIO instruction and ARC TAP sequencing, EEPROM preservation, failure handling,
MEC1503 image discovery and surrounding flash preservation, plus regression
checks for the existing tools. MEC1503 and MEC1663 have not been physically
tested with Spark.

The release build runs the Python host/GUI tests and native C firmware tests,
compiles all ten Pico board profiles and checks their UF2 board/family/build
metadata. Packaged startup and GUI checks use temporary settings with physical
USB discovery disabled. NPCX and MEC flash tests use simulated targets.
Release test counts and checksums are recorded with each GitHub Release.

Report EC, battery or interface results in [GitHub Issues](https://github.com/raczzoli/spark/issues).
Include the Pico model, application/firmware versions, target model and operation.
For EC operations, include the log; for batteries, include the diagnostic report
and controller ID if available. State whether the result is a read, identification
or a completed programming/recovery operation.

See [ENE protocol details](docs/ENE.md) and [battery diagnostics](docs/BATTERIES.md)
for model-specific behavior and technical references.

## Build from source

Python 3.10+ on Windows:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r app\requirements.txt
.\.venv\Scripts\python.exe -m app
```

To build the complete package, install `requirements-release.txt` and
`requirements-test.txt`, the Raspberry Pi Pico SDK with submodules, CMake,
Ninja and the Arm GNU toolchain, then run:

```powershell
.\.venv\Scripts\python.exe devtools/build_release.py --sdk C:/path/to/pico-sdk
```

The builder runs the automated tests and creates **Spark.exe**, board-specific
UF2 files and SHA-256 manifests in `release/`. See [build instructions](docs/RELEASING.md)
and the [code map](docs/ARCHITECTURE.md) for development details.

## License and credits

Project source is licensed under **GNU GPL v2 or later** (`GPL-2.0-or-later`);
see [LICENSE](LICENSE).

ITE implementation draws on Chromium OS EC `iteflash` and the entry waveform
from `I2C-Pico-USB-ITE-EC-prog`. ENE implementation draws on flashrom and
Jack O'Neo's extension with contributor reports. Battery connector references
link their public sources. See [source attribution](docs/THIRD_PARTY.md).
Bundled libraries retain their own licenses; Qt/PySide6 notices are included
with the Windows application.

Developed by **R89 Repairs** | [www.r89-repairs.ro](https://www.r89-repairs.ro)
