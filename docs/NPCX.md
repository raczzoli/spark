# NPCX implementation and protocol

The EC workspace uses `app/npcx.py` through the existing tagged USB serial
transport. `firmware/swd.c` implements SWD and AHB-AP access;
`firmware/npcx.c` executes FIU/UMA transactions while the EC core is halted.
It does not overwrite target RAM or execute a loader. The FIU sequences are
adapted from the OpenOCD loader, performed through debug memory accesses.
This favors a small self-contained implementation over maximum transfer speed.
Model IDs, capacities and available operations are listed in README.

## USB commands

Capability: `NPCX_SWD1`. Commands also accept the existing `@XXXXXXXX` framing.

| Command | Response / effect |
| --- | --- |
| `NPCXOPEN model dio clk` | `NPCXOPEN DPIDR=hhhhhhhh SOC=hhhhhh JEDEC=hhhhhh SIZE=decimal SR1=hh SR2=hh` |
| `NPCXCHECK` | Recheck halted/reset state, SOC identity and JEDEC ID |
| `NPCXREAD aaaaaa` | One aligned 256-byte page, hex encoded |
| `NPCXERASE aaaaaa` | One aligned 4096-byte sector |
| `NPCXWRITE aaaaaa hex` | One aligned 256-byte page |
| `NPCXCLOSE` | Restore saved target configuration and release GPIOs |

`SOC` is vendor, generation and device bytes from MSWC registers 20/1C/22.
It is a hardware tuple, not proof of the text printed on the package.
`RELEASE` and `ENDSESSION` close NPCX too. ITE/ENE/PD/SMBus commands are blocked
while NPCX owns the pins. Opening NPCX first ends the previous EC session.
Metadata commands HELLO/CAPS/INFO/SYNC remain available.

SWD uses a JTAG-to-SWD selection sequence, one turnaround cycle, even parity,
bounded WAIT retries, AP posted-read completion and explicit byte-lane handling.
FAULT, parity, missing ACK and sticky AP errors stop the command. No accepted
write is replayed. AHB transfers explicitly set TAR, including at 1-KiB boundaries.
Nominal clock half-period is at least 1 microsecond; GPIO/software overhead
reduces the actual frequency. The implementation uses APSEL 0 and Cortex-M4.

NPCX commands have a 15-second firmware deadline and the host allows 20 seconds
for page/erase/open operations. Cleanup gets a separate one-second budget.
An idle session expires after 30 seconds. Close releases GPIOs even if the EC
has stopped responding. No additional application or USB interface is required.

## Flash geometry and protections

The JEDEC allowlist follows OpenOCD: EF4012=256 KiB, EF4013=512 KiB,
EF4014=1024 KiB. Other IDs fail rather than using a guessed fallback capacity.
The full selected image must match the detected capacity before any erase.
The additional device profiles also enforce the capacity in the Nuvoton DTS.
The 192/256/320/384 KiB execution-memory regions at 0x100xxxxx are not substituted
for the SPI NOR capacity. NPCX4 uses CS0; the included NPCX7/9 profiles use CS1.
Reads use FIU opcode 03, so no direct-memory flash mapping/cache assumption is
needed (NPCX4's DTS and legacy OpenOCD configuration use different mapped bases).

Write enable is checked before each erase/page program. Status BP and CMP
protection, busy and suspend flags are checked. The implementation never writes
flash status registers, clears BP/QE bits, changes OTP, or attempts debug unlock.
Sector erase uses opcode 20, page program 02, with completion polling. Erase
alone reports command completion; Write performs full image readback verification.
All-FF pages are skipped during programming after erase. Read makes one pass.

DEVALT0, DBGFRZEN3, UMA_ECTS and core debug control are saved and restored.
An already halted core stays halted. A core halted by Spark is resumed after
successful identification/read cleanup. Once erase or programming starts, close
leaves the core halted, including on idle expiry or host disconnection; power-cycle
the board after restoring its firmware to load the image. A failed operation
latches the session and prevents further flash commands; the core is also left
halted on close after a failure. The selected device and halted/reset state are
checked at each page/sector boundary.

## Primary implementation sources

- [OpenOCD NPCX driver](https://github.com/openocd-org/openocd/blob/d8e9ca811508120c085fd541f2a82236fe371ee3/src/flash/nor/npcx.c)
  and [FIU loader](https://github.com/openocd-org/openocd/tree/d8e9ca811508120c085fd541f2a82236fe371ee3/contrib/loaders/flash/npcx):
  JEDEC IDs, 4-KiB sectors, 256-byte pages, FIU registers and SPI command sequences.
  The reference's status-register clearing is deliberately not included.
- [OpenOCD NPCX configuration](https://github.com/openocd-org/openocd/blob/d8e9ca811508120c085fd541f2a82236fe371ee3/tcl/target/npcx.cfg)
  and [manual](https://openocd.org/doc/html/Flash-Commands.html): debug transport and
  generic family driver. The generic family declaration does not enumerate OEM
  package suffixes.
- [Nuvoton Zephyr device definitions](https://github.com/zephyrproject-rtos/zephyr/tree/15a2b1b33e2b414f67ca7d2b742396330769b835/dts/arm/nuvoton):
  `npcx7m6fb.dtsi`, `npcx7m6fc.dtsi`, `npcx7m7fc.dtsi`, `npcx9m3f.dtsi`,
  `npcx9m6f.dtsi`, `npcx9m7f.dtsi`, `npcx4m8f.dtsi` contain device IDs, flash
  capacity and chip-select configuration; `npcx/npcx7.dtsi`, `npcx9.dtsi`,
  `npcx4.dtsi` contain generation values 07/09/0A.
- [NPCX7M6FB board](https://docs.zephyrproject.org/latest/boards/nuvoton/npcx7m6fb_evb/doc/index.html),
  [NPCX9M6F board](https://docs.zephyrproject.org/latest/boards/nuvoton/npcx9m6f_evb/doc/index.html)
  and [NPCX4 OpenOCD configuration](https://github.com/zephyrproject-rtos/zephyr/blob/15a2b1b33e2b414f67ca7d2b742396330769b835/boards/nuvoton/npcx4m8f_evb/support/openocd.cfg):
  explicitly configured programming paths and commercial part-name mappings.
- [Chromium EC NPCX](https://github.com/coreboot/chrome-ec/tree/ad41bf945927e186eaad768a9d51f45ada67b9b9/chip/npcx):
  `registers.h`, `system.c`, `config_chip-npcx7.h`, `config_chip-npcx9.h` supply
  vendor 20, MSWC ID registers, automatic debug freeze and commercial names.
- [ARM CMSIS-DAP transfers](https://arm-software.github.io/CMSIS_5/DAP/html/group__DAP__Transfer.html):
  DP/AP access and error responses. Spark's GPIO transport is its own implementation.

Only NPCX profiles using these documented layouts were added. NPCE, NPCT, NPCK,
external-only flash arrangements and other OpenOCD processor families are not
implicitly enabled by this feature.
