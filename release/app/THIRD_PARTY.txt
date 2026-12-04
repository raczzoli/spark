# Source attribution

- The battery connector catalog contains factual signal assignments, model names
  and source links from [LötLabor Jena's public battery table](https://loetlabor-jena.de/doku.php?id=projekte:pinout:laptopbatteries:start),
  [Power Cartel's PackProbe observations and owner reports](https://powercartel.com/projects/packprobe/battery-connection/)
  and individually reviewed public posts on the
  [NLBA battery pinout forum](https://www.laptopu.ro/community/laptop-battery-pinout/).
  Every record links its source; unknown contacts remain unknown. No NLBA software,
  private database, firmware, photographs or connector artwork is bundled. The
  connector drawings and host/device SMBus implementation are original code.
  These community references are not manufacturer verification of every pack.
- The separate battery brand registry includes the 31 factual brand labels
  observed in NLBA 5.2.4's visible Battery Pinout selector. Only these names and
  provenance metadata are bundled; no vendor program code or pinout database
  is included. Spark also lists manufacturers found in its own model catalog.
- Additional model/part-number identities come from
  [Lenovo's Battery Information Finder](https://www.lenovo.com/content/dam/lenovo/site-design/esg-document-library/global/battery-msds/BatteryInformationFinder.xlsx),
  [HP's Notebook/Tablet battery SDS library](https://h20195.www2.hp.com/v2/library.aspx?doctype=103),
  [HP's supplier battery-name table](https://h20195.www2.hp.com/v2/getpdf.aspx/c07284208.pdf),
  [Dell's BYD battery SDS](https://i.dell.com/sites/csdocuments/Legal_Docs/en/BYDSDS20210101.pdf)
  and the [public Creeson supplier catalog](https://www.laptopu.ro/wp-content/uploads/wpforo/default_attachments/1612006850-laptopS-PINOUT.pdf).
  Only factual identifiers and source links are bundled from these model lists;
  no connector wiring is inferred from them. Original spreadsheets/PDFs remain
  linked source documents rather than redistributed application assets.
- SBS register definitions follow the
  [SBS Smart Battery Data Specification 1.1](https://sbs-forum.org/specs/sbdat110.pdf).
  The TI profile follows the
  [TI bq40z50-R3 technical reference SLUUBU5A](https://www.ti.com/lit/ug/sluubu5a/sluubu5a.pdf).
  These documents are linked, not redistributed. See [battery scope](BATTERIES.md).

- The ITE DBGR register and SPI follow-mode sequences in `app/ec.py` and the
  algorithms in `firmware/ite_flash.c` and entry waveform in
  `firmware/ite_dbgr.c` were adapted from the Chromium OS EC
  `iteflash` implementation. Copyright The Chromium OS Authors. Its source
  and BSD-style license are available at
  [Chromium OS EC iteflash](https://chromium.googlesource.com/chromiumos/platform/ec/+/main/util/iteflash.cc)
  and [Chromium OS EC license](https://chromium.googlesource.com/chromiumos/platform/ec/+/main/LICENSE).
  A copy of the BSD license is included at
  [Chromium-OS-EC-BSD.txt](licenses/Chromium-OS-EC-BSD.txt).
- The DBGR entry pattern and IT5570 v2 command selection were also informed by
  [JohnDoe150489's I2C-Pico-USB-ITE-EC-prog](https://github.com/JohnDoe150489/I2C-Pico-USB-ITE-EC-prog),
  Copyright 2026 JohnDoe150489, MIT license. No GPIO or USB implementation
  from that fork is bundled here.
- That fork derives from
  [Daniel Quadros's I2C-Pico-USB](https://github.com/dquadros/I2C-Pico-USB).
  This project does not bundle its USB transport or firmware.
- ENE EDI register access and page erase/program/read sequences in
  `firmware/ene_edi.c` and `app/ene.py` were adapted from
  [flashrom edi.c](https://github.com/flashrom/flashrom/blob/main/edi.c) by
  Paul Kocialkowski and flashrom contributors, GPL-2.0-or-later. The common
  ENE engine and KB9542GF F0/07 entry behavior follow upstream flashrom;
  additional group signatures were published by
  [Jack O'Neo and contributors in his flashrom extension notes](https://eletronicabr.com/forums/topic/111881-ler-e-gravar-kbc-ene-kb90xx-com-o-gravador-ch341a-usando-flashrom-no-mint-linux/).
  [ENE implementation notes](ENE.md) distinguish the two sources and
  the revision-specific watchdog behavior.

- The NPCX FIU register and SPI-NOR programming sequences in `firmware/npcx.c`
  are adapted from [OpenOCD's NPCX loader](https://github.com/openocd-org/openocd/tree/d8e9ca811508120c085fd541f2a82236fe371ee3/contrib/loaders/flash/npcx),
  Copyright 2020 Nuvoton Technology Corporation, Mulin Chao and Wealian Liao,
  GPL-2.0-or-later. The [NPCX driver](https://github.com/openocd-org/openocd/blob/d8e9ca811508120c085fd541f2a82236fe371ee3/src/flash/nor/npcx.c)
  supplies its JEDEC allowlist. No OpenOCD executable or RAM-loader binary is
  distributed. Model/register facts also follow Nuvoton's Zephyr device trees
  and Chromium EC register definitions, linked in [NPCX](NPCX.md).
- The MEC SWD driver is an original implementation based on numeric hardware facts
  in Microchip data sheets/DFP register descriptions and Winbond documentation,
  linked in [MEC](MEC.md). No Microchip DFP code, vendor programming binary,
  OpenOCD executable or Zephyr driver is bundled for MEC. The test evidence
  fixture records package IDs/register addresses and source archive hashes.
  The SWD GPIO implementation is original and follows ARM's documented protocol.
- The ARC debug transactions in `firmware/arc.c` and main-flash sequences in
  `firmware/mec1663.c` are adapted from
  [Glasgow Interface Explorer](https://github.com/GlasgowEmbedded/glasgow/tree/7e05f1304476b40f17d82fbfd9c0329ffe380862/software/glasgow),
  Copyright Glasgow Interface Explorer contributors, under its 0BSD license.
  A copy is included in [Glasgow-0BSD.txt](licenses/Glasgow-0BSD.txt).
  The Pico JTAG PIO/DMA transport, USB commands and application integration are
  original code. Glasgow and OpenOCD are not runtime dependencies.

The Raspberry Pi Pico SDK, Arm toolchain, and local build caches are not
included in the source repository. UF2 binaries link Pico SDK and TinyUSB code;
the candidate builder includes their license texts under
`pico-firmwares/licenses/`. The packaged GUI
contains PySide6/Qt and PySerial. They retain their own licenses: Qt for
Python is offered under LGPLv3/GPLv3 or commercial terms, and PySerial 3.5
is BSD-3-Clause. The source repository and Windows release include the
applicable [LGPLv3](licenses/LGPL-3.0.txt),
[GPLv3](licenses/GPL-3.0.txt), and
[PySerial BSD](licenses/PySerial-BSD.txt) texts. Review the bundled Qt
component notices when publishing a new build.
