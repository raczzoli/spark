Spark - EC Programmer + PD Controller + Battery Analyzer 0.7.0 / 521faec9e613

Automated tests passed. See docs/ENE.md for protocol details.
Run app/Spark.exe; pico-firmwares/ contains board-specific UF2 files.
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
EC Read uses one pass over the selected range; no automatic duplicate reads.
Write erases, programs and verifies; no automatic backup.
ITE IT51xx/IT55xx/IT8xxx: Read, Write, Erase; Write verifies the complete image.
Size: numeric/manual for ITE (64/128/192/256/384/512/1024 KiB); automatic and locked for ENE.
ENE: GP2 CLK, GP3 DI, GP4 DO, GP5 CS, common GND; confirm target strap/pins.
ENE models: KB9012QF, KB9022Q, KB9028Q, KB902FQ C, KB9052QD, KB9052QE (128 KiB).
KB9548QF2 A0/07: 160 KiB, model-specific EDI wiring.
Microchip MEC: MEC1527 and MEC1727; Read, Write, Erase and verification of their complete integrated flash.
MEC Size is fixed at 512 KiB; the application verifies SST25PF040C identity. No manual layout, CS or offset selection.
MEC uses existing board SPI routing; SWD must be enabled and other flash users stopped. Active eSPI SAF is rejected.
MEC defaults: GP3 SWDIO, GP2 SWCLK, common GND; target powered by its board. No OpenOCD/MPLAB installation.
Other MEC models are excluded from the application catalog pending complete storage/access profiles. See README.
Nuvoton NPCX: SWD read, sector erase, page program and full verification in the same Pico firmware.
Select the model; flash capacity is detected from JEDEC ID. No OpenOCD installation required.
NPCX defaults: GP3 SWDIO, GP2 SWCLK, common GND; target powered by its board.
NPCX protected flash remains readable; automatic unprotection and locked-debug recovery are not provided.
NPCX model IDs, flash capacities and operation limits are documented in the repository README.
Source and instructions: https://github.com/raczzoli/spark
