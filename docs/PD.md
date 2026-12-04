# PD controller memory access

The exact model chooses its storage geometry and host protocol. It is not a
silicon-ID allowlist: compatible responses are not rejected merely because the
reported part ID differs. Target power, firmware configuration, bus access and
read protection can still determine which commands the controller accepts.

## TI external SPI

The profiles TPS65987S, TPS65987D (DH), TPS65988 (DH), TPS65981, TPS65982,
TPS65986, TPS65987DDK, TPS65988DK and TPS65983B use the TI 4CC flash command path.
`FLrd` reads 16 bytes; `FLad` selects a programming address; `FLwd` writes data;
`FLem` erases 4 KiB sectors. Write includes complete readback verification.

SPI capacity belongs to the external memory, not the PD part number. Size has no
default and is selected for each board. A blank SPI or a different boot mode can
prevent flash commands from working even when ordinary I2C registers respond.
Spark does not automatically reset or RAM-patch the controller.

Sources:

- [TI TPS65981/82/86 host interface, SLVUAN1A](https://www.ti.com/lit/ug/slvuan1a/slvuan1a.pdf), section 4.10.
- [TI TPS65987DDH/88DH host interface, SLVUBH2B](https://www.ti.com/lit/ug/slvubh2b/slvubh2b.pdf), section 4.11.
- [TI TPS65987DDK datasheet](https://www.ti.com/lit/ds/symlink/tps65987ddk.pdf)
  and [TPS65988DK datasheet](https://www.ti.com/lit/ds/symlink/tps65988dk.pdf), SPI boot and host interface.
- [TI TPS65983B datasheet](https://www.ti.com/lit/ds/symlink/tps65983b.pdf), external SPI and block host interface.
- [TI's DDK flash-programming guidance](https://e2e.ti.com/support/power-management-group/power-management/f/power-management-forum/1371879/tps65987ddk-program-fw-into-an-empty-flash-via-i2c): FLxx commands and the restrictions of Safe Configuration with blank flash.

The DK and TPS65983B profiles reuse the documented FLxx path; the datasheets alone do not
establish that every installed firmware exposes those commands in every mode.
Command rejection, timeout and verification failure are reported as failures.

## Cypress / Infineon internal flash

Profiles cover CYPD3125-40LQXI (CCG3) and CYPD4125-40LQXI,
CYPD4126-40LQXI, CYPD4225-40LQXI, CYPD4226-40LQXI and
CYPD4236-40LQXI (CCG4), CYPD5125-40LQXI, CYPD5126-40LQXI,
CYPD5225-96BZXI, CYPD5235-96BZXI, CYPD5236-96BZXI (CCG5/5C) and CYPD6125-40LQXI
(CCG6), each with 128 KiB of flash. CYPD6227-96BZXI (CCG6DF) has 64 KiB.
Row sizes are 128 bytes for CCG3/CCG6DF and 256 bytes for CCG4/5/6.

Read requires the 16-bit HPI register interface and firmware that enables flash
reads. Spark reads the last bootloader row from registers `0x0004-0x0005`, enters
flash access with `P` at `0x000A`, requests rows with `F,0,row_lo,row_hi` at
`0x000C`, waits for response `0x03`, and reads the row buffer at `0x0200`.
Device interrupt status is polled; an interrupt wire is not required. Flash mode
is exited after the operation while the transport remains synchronized.

The binary starts immediately after the reported bootloader boundary and ends
at the physical flash end. No bootloader bytes are fabricated or padded. Its
`.pd.json` records `flash_start`, actual byte length, protocol and model. The
displayed Size is the physical flash capacity; the saved file is smaller by the
bootloader region. The silicon ID identifies a part type, not a unique unit.

Write accepts the exact firmware-region dump or a complete flash binary; in the
latter case the bootloader prefix is excluded. CY metadata (64 bytes) and IF
metadata (128 bytes) are recognized, firmware bounds and non-overlap checked, and
each marked firmware's checksum or CRC32 validated before bootloader entry.
At least one recognized valid firmware image is required. Input is binary;
Intel HEX, CYACD and signed vendor update containers are not parsed.

Write/Erase request the HPI bootloader with `J` at `0x0007`, wait through reset,
and recheck the silicon information and bootloader boundary. Only a separate HPI
bootloader reporting BOOT mode is used; failure to enter it stops before flash
modification. A changed I2C address requires reconnecting. Active application
firmware is never overwritten while it is running.

Erase clears the two metadata rows first, then the firmware body rows, using
full-row writes of zero (the documented flash-row-clear operation). Write then
programs the image body and commits metadata last, respecting the original
sequence priority. Every row write is read back immediately; a complete region
verification follows. Finally the controller validates each programmed firmware.

Some controller bootloaders generate the metadata sequence counter as one plus
the other valid image's sequence, or one when the other image is invalid. Spark
accepts that difference only at a documented CY/IF sequence field, after checking
the exact increment using the controller's firmware-validation result. Every
other byte is compared. Erase leaves metadata invalid, but these generated
counter fields may remain nonzero. This is not an `FF`-blank SPI erase.

No final reset is issued: the controller stays in BOOT until the user power-cycles
it after restoring firmware. The protected bootloader, SROM and supervisory rows
are not modified. Full bootloader replacement needs the appropriate SWD access.
HPI flash access can be disabled by installed firmware or protection settings.
CCG6DF hybrid secondary-base layouts require a different update flow and are not
handled by this standalone-bootloader path; the documented separate-bootloader
dual-application layout uses the same row protocol as the other profiles.

Sources:

- [Infineon CCGx programming specifications, 002-22328](https://www.infineon.com/assets/row/public/documents/30/436/infineon-ccgx-cypdxxxx-programming-specifications-programming-specifications-en.pdf), flash geometry and protection.
- [Infineon CCG4 application note, AN210771](https://www.infineon.com/assets/row/public/documents/30/42/infineon-an210771-getting-started-with-ez-pd-ccg4-applicationnotes-en.pdf), HPI register organization.
- [Infineon HPI register and response definitions](https://infineon.github.io/hpi/html/group__group__hpis__enums.html)
  and [command signatures](https://infineon.github.io/hpi/html/group__group__hpim__macros.html).
- [Infineon bootloader flash access implementation](https://github.com/Infineon/mtb-example-pmg1-i2c-bootloader/blob/master/src/system/flash.c), bootloader exclusion and metadata updates.
- [Infineon boot metadata and CRC32 validation](https://github.com/Infineon/mtb-example-pmg1-i2c-bootloader/blob/master/src/system/boot.h)
  and [implementation](https://github.com/Infineon/mtb-example-pmg1-i2c-bootloader/blob/master/src/system/boot.c).
- [Upstream fwupd CCGx HPI implementation](https://github.com/fwupd/fwupd/blob/main/plugins/ccgx/fu-ccgx-hpi-device.c), register framing, device events and row-read transaction.
- [Cypress/fwupd CY metadata structure](https://github.com/fwupd/fwupd/blob/main/plugins/ccgx/fu-ccgx.rs).
- [Infineon CCGx Host SDK guide](https://www.infineon.com/assets/row/public/documents/30/316/infineon-ez-pd-ccgx-host-sdk-user-guide-productqualificationreport-en.pdf), flash maps and standalone/hybrid boot architecture.
- [Infineon CCG5 datasheet](https://www.infineon.com/assets/row/public/documents/30/49/infineon-ez-pd-ccg5-usb-type-c-port-controller-datasheet-en.pdf), ordering codes and internal flash.

## STUSB4500 / STUSB4700 / STUSB4710 internal configuration NVM

The five 8-byte customer sectors form a 40-byte binary image. They hold startup
configuration and PDO parameters, not executable firmware. Size is automatic and
disabled in the UI. No external SPI is involved.

All three profiles expose this 40-byte geometry. The register interface has no
TI block-length prefix. NVM access uses the FTP
key at `0x95`, control registers `0x96-0x97` and data buffer at `0x53`.
STUSB4500 uses control bit 7 for NVM power; STUSB4700/4710 leave it clear
and apply the documented reset pulse. This difference is selected by model.
Erase selects all customer sectors, performs soft programming and then erase.
Write loads and programs each sector, then reads every byte back. Completion
polling is bounded; writes are never automatically retried. The NVM interface is
relocked on completion when the USB transport remains synchronized. A timeout
with unknown outcome does not queue another target command.

Write accepts exactly 40 bytes in sector 0 through sector 4 order. It does not
parse ST GUI text or C-header exports. No automatic controller reset is issued;
power-cycle afterwards to load the programmed configuration. Erase removes the
configuration and is not a factory-default restoration. NVM has finite write
endurance, so ordinary connection and Read never erase or program it.

Sources:

- [STUSB4500 software and NVM documentation](https://github.com/usb-c/STUSB4500), storage size and programming overview.
- [ST NVM access reference](https://github.com/usb-c/STUSB4500/blob/master/NVM_Flasher/Src/NVM/USBPD_CUST_NVM_API.c)
  and [register definitions](https://github.com/usb-c/STUSB4500/blob/master/NVM_Flasher/Src/NVM/USB_PD_defines.h).
- [ST's NVM customization library](https://www.st.com/en/embedded-software/stsw-stusb004.html).
- [STUSB4700/4710 NVM register and programming specification](https://community.st.com/ysqtg83639/attachments/ysqtg83639/interface-connectivity-ics-forum/11900/1/TNxxx%20-%20STUSB4700%20NVM%20Description.pdf).

## Verification performed

The new protocol paths are checked with software target models and isolated Qt
settings: complete CCG read/erase/restore cycles on every profile, independent
CY checksum and IF CRC32 firmware validation, generated counters, protected
bootloader preservation, metadata commit ordering, corrupt rows, rejected boot
requests, changed boundaries and unknown USB outcomes. ST checks cover all three
models' read/erase/program/readback/relock sequences and their power-control bits.
GUI checks cover image sizes, operation controls and backup offset metadata.
These checks do not exercise electrical timing or an actual CCG/STUSB controller. Existing TI regression
tests cover its transport and destructive-operation checks. No additional
physical-controller tests are claimed by adding profiles.
