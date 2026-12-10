# Source attribution

- BIOS Extractor bundles [uefi_firmware 1.17](https://github.com/theopolis/uefi-firmware-parser),
  Copyright Teddy Reed, Hector Martin and contributors, MIT license. Its
  native EFI/Tiano and LZMA compression module includes Intel/Nikolaj Schlej
  BSD-licensed code, the Intel BSD-2-Clause-Patent decompressor, and Igor Pavlov's
  public-domain LZMA SDK. The original notices and license texts are in
  [UEFI-Firmware-MIT.txt](licenses/UEFI-Firmware-MIT.txt),
  [UEFI-Compression-Notices.txt](licenses/UEFI-Compression-Notices.txt),
  [BSD-3-Clause.txt](licenses/BSD-3-Clause.txt) and
  [BSD-2-Clause-Patent.txt](licenses/BSD-2-Clause-Patent.txt).
  Spark's Intel descriptor adapter follows the numeric region definitions and
  table-boundary approach documented by
  [coreboot ifdtool](https://github.com/coreboot/coreboot/tree/main/util/ifdtool),
  GPL-2.0-only. No UEFITool, UEFIExtract, ImHex or Fiano executable is bundled.
  Insyde iFlash, Dell PFS envelope/name-descriptor layouts and AMI/Intel BIOS Guard fields follow
  [BIOSUtilities](https://github.com/platomav/BIOSUtilities), Copyright
  2019-2025 Plato Mavropoulos, BSD-2-Clause-Patent; its notice is included in
  [BIOSUtilities-BSD-2-Clause-Patent.txt](licenses/BIOSUtilities-BSD-2-Clause-Patent.txt).
  Spark's region identification and export adapter is original code; no
  BIOSUtilities executable or vendor BIOS image is bundled.
  ITE power-on signature anchors and placement are numeric hardware-format facts
  documented in [System76's public ITE signature source](https://github.com/system76/ec/blob/master/src/ec/ite/signature.c).
  The detector and CRC implementation are original code. No System76 firmware
  code or vendor EC image is bundled; public binary samples are used only for
  local file-validation checks.
  Insyde HFDM numeric fields and region GUIDs follow
  [UEFITool's format definitions](https://github.com/LongSoft/UEFITool/blob/new_engine/common/ffs.h)
  and its [CC0 Insyde map schema](https://github.com/LongSoft/UEFITool/blob/new_engine/common/ksy/insyde_fdm.ksy).
  The PHCM v0 layout and SHA-256 records follow the
  [Chromium OS EC MEC17xx packer](https://chromium.googlesource.com/chromiumos/platform/ec/+/main/chip/mchp/util/pack_ec.py),
  whose BSD notice is included in [Chromium-OS-EC-BSD.txt](licenses/Chromium-OS-EC-BSD.txt).
  PHCM v3 header and authentication-trailer fields follow the public
  [MEC172x packer](https://chromium.googlesource.com/chromiumos/platform/ec/+/fd8bde2dcd3910e90482ce83cd0eb6b8208ac10a/chip/mchp/util/pack_ec_mec172x.py),
  under the same Chromium OS BSD notice. The original P-384 verifier uses the
  mathematical parameters in [Standards for Efficient Cryptography 2 (SEC 2)](https://www.secg.org/sec2-v2.pdf)
  and is checked against the public [RFC 6979 A.2.6 test vector](https://www.rfc-editor.org/rfc/rfc6979#appendix-A.2.6).
  Compal EC-ROM directory parsing and preservation-based reconstruction are
  original code. Compal directory fields were cross-checked against independent
  official firmware samples; no OEM code, key or binary is redistributed.
  NDS32 branch encoding follows the
  [Andes ISA specification](https://docs.alexrp.com/nds32/nds32.pdf).
  These adapters are original read-only parsers; no upstream parser executable
  or vendor firmware image is bundled.
  AMI ROM-layout file/section GUIDs are published in
  [uefi_firmware's AMI GUID dictionary](https://github.com/theopolis/uefi-firmware-parser/blob/main/uefi_firmware/guids/efiguids_ami.py).
  Spark cross-checks the observed address/offset/size records against complete
  UEFI volumes before using them as controller image bounds. ENE Haru identity
  references include the public [EC format discussion](https://github.com/BeardOverflow/msi-ec/discussions/98);
  the bounded boot-header adapter is original code and does not infer a chip model.
  RSA-PSS verification follows [RFC 8017](https://www.rfc-editor.org/rfc/rfc8017#section-9.1.2).
  No RFC source code is copied; generated test signatures were independently
  checked with Windows CNG. Embedded firmware keys are used only for internal
  consistency checks, not vendor authentication.
  The HP signed EC adapter is original code based on binary-format observations
  validated against official HP N75/N76/N87 images in
  [SP113864](https://ftp.hp.com/pub/softpaq/sp113501-114000/sp113864.html) and
  [SP113806](https://ftp.hp.com/pub/softpaq/sp113501-114000/sp113806.html).
  Tests use a generated, public test-only RSA key and synthetic payloads.
  No HP firmware, vendor key or updater is bundled.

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
