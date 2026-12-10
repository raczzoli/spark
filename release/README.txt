Spark - EC Programmer + PD Controller + BIOS Utils + Battery Analyzer 0.9.0 / 0850311aa791

Automated tests passed. See docs/ENE.md for protocol details.
Run app/Spark.exe; pico-firmwares/ contains board-specific UF2 files.
Spark checks for a newer stable GitHub Release at each launch. Download ZIP opens the package in your browser; Later dismisses the notice until the next launch.
Close Spark when ready, extract the new ZIP and run its Spark.exe. The app and Pico firmware are not replaced automatically.
BIOS Utils > BIOS Extractor: open/drop a local image to list identified major regions (BIOS, EC, USB-PD, ME and others). No Pico required.
Each row has a visible Download BIN button in the last column. Component BIN saves incomplete EC/PD components separately; it is not a whole-chip image.
EC/PD Flash BIN exports recognized zero-based flash images; match the destination controller, board and capacity. No size padding is performed.
No chip BIN explains missing flash layout/data; Export component separately saves the original block for format-aware tools.
Export all ZIP includes available EC/PD flash images and other regions; unsupported EC/PD components are omitted and listed in EXPORT.txt/tree.json.
HP signed components, standalone PHCM blocks and partial CCG updates are not complete chip dumps. No physical programming tests were performed for these extraction checks.
ENE banked/Compal-directory images and complete Microchip PHCM v0/v1/v3 images with validated boot tags can be exported as flash BINs. PHCM v1 reconstruction supports digest-only records; external signing keys are not inferred.
ITE CRC extents can be shorter than the image; complete EC package/map bounds are revalidated before retaining the remaining flash bytes. AMI maps support mixed absolute/relative addresses and bounded NDS32 CRC images.
Build with chip dump reconstructs supported PHCM v0/v1/v3, ITE CRC mirrors or CCG components using matching records in a complete dump from the same board. Boot data, other banks and all bytes outside the mapped records are preserved; no missing data is invented.
OEM UEFI update capsules retain their package label and headers; they are not offered as complete SPI chip images.
Package targets and versions remain visible; identical payloads are marked while their separate targets/locations are retained. CCG update payloads keep their declared package bounds.
Identification uses Intel/Insyde/AMI/Compal maps, AMI BIOS Guard, compressed Dell PFS, PHCM v0/v1/v3, HP RSA/PSS, bounded ITE/ENE images and CCG CY/IF PD metadata. Not identified does not mean absent.
BIOS images: up to 128 MiB. Encrypted/proprietary contents require a supported parser; EC/PD payloads are not inferred from arbitrary bytes.
Install only the UF2 matching your board. Pico 2 H uses Pico-2-RP2350.uf2.
Default ITE pins: GP3 SDA, GP2 SCL, common GND. Default timing is unchanged.
PD Controller: TI 4CC host interface; read, erase, write and complete verification of external SPI flash.
CCG HPI: read, erase, write and verification of firmware regions; bootloader preserved, CY/IF metadata checked.
CCG Write accepts a region dump or full-flash binary; power-cycle afterwards to start the firmware.
CCG requires a separate HPI bootloader; hybrid secondary-base layouts and SWD/SROM replacement are not included.
STUSB4500/4700/4710: read, erase, write and complete verification of 40-byte configuration NVM, not executable firmware.
Default PD pins: GP3 SDA, GP2 SCL, common GND; target powered separately.
Select the PD model; its host address is discovered automatically.
External SPI: locate the flash chip, determine its capacity and select Size manually; no size is preselected.
Size stays visible beside SDA/SCL; internal-memory profiles show their capacity with editing disabled.
Battery tab: offline connector search, SBS readings, monitoring, PDF/JSON/CSV reports.
Default battery pins: GP7 DATA, GP9 CLOCK, common GND; battery B+ stays off Pico.
Physical pin numbers are shown only for the standard 40-pin Pico footprint.
TI bq40z50-R3 access profile needs the battery's own keys.
ID 4555 / firmware 0003 supports read-only diagnostics; no service commands.
EC Read uses one pass over the selected range; MEC1663 checks repeated word samples for read glitches.
Write erases, programs and verifies; no automatic backup.
ITE IT51xx/IT55xx/IT8xxx: Read, Write, Erase; Write verifies the complete image.
Size: numeric/manual for ITE (64/128/192/256/384/512/1024 KiB); automatic and locked for ENE.
ENE: GP2 CLK, GP3 DI, GP4 DO, GP5 CS, common GND; confirm target strap/pins.
ENE models: KB9012QF, KB9022Q, KB9028Q, KB902FQ C, KB9052QD, KB9052QE (128 KiB).
KB9548QF2 A0/07: 160 KiB, model-specific EDI wiring.
Microchip MEC1503: automatic detection, Read, Write, Erase and verification of one or two PHCM v1 EC images, independent of laptop model.
MEC1503 Size comes from boot metadata. Write accepts a Read backup, a PHCM v1 image, a supported Lenovo EC capsule or a valid tagged flash dump, matching the detected image geometry.
MEC1503 Erase retains boot headers and clears firmware/trailers. Boundary sectors are restored and verified to preserve other flash contents. Uses configured SAF or direct SPI.
Only ROM-declared EC images are included; unknown layouts or auxiliary data outside those images are not inferred. No whole-BIOS mode.
MEC1527 and MEC1727: Read, Write, Erase and verification of complete integrated SST25PF040C flash. Active SAF is rejected for these profiles.
MEC1527/MEC1727 Size is fixed at 512 KiB. No manual layout, CS or offset selection.
MEC1663: fixed 256 KiB internal flash, Read/Write/Erase and complete verification through ARC/JTAG. EEPROM preserved.
MEC1663 defaults: GP3 TMS, GP2 TCK, GP4 TDI, GP5 TDO; optional nTRST. Select GPIOs in the application.
SWD MEC models use existing board flash routing; SWD must be enabled and other flash users stopped. No unlocking or automatic unprotection.
SWD MEC defaults: GP3 SWDIO, GP2 SWCLK, common GND; target powered by its board. No OpenOCD/MPLAB installation.
Other MEC models are excluded from the application catalog pending complete storage/access profiles. See README.
Nuvoton NPCX: SWD read, sector erase, page program and full verification in the same Pico firmware.
Select the model; flash capacity is detected from JEDEC ID. No OpenOCD installation required.
NPCX defaults: GP3 SWDIO, GP2 SWCLK, common GND; target powered by its board.
NPCX protected flash remains readable; automatic unprotection and locked-debug recovery are not provided.
NPCX model IDs, flash capacities and operation limits are documented in the repository README.
Source and instructions: https://github.com/raczzoli/spark
