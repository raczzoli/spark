# BIOS Extractor

**BIOS Utils** sits before **Battery Analyzer**. Its left menu initially contains
**BIOS Extractor**; the right side lists identified major firmware regions.
Browse to a BIOS image or drop one onto the page. No Pico connection is needed.

- Results use names such as **BIOS**, **EC**, **USB-PD**, **Intel ME / CSME**,
  **GbE** and **Flash descriptor**. Only regions identified in the input appear;
  internal UEFI volumes, drivers, GUIDs and sections are not listed.
- **Download BIN** on an EC/PD row exports a recognized zero-based flash image,
  preserving its exact bytes. Match the destination board, controller and flash
  capacity; capacity is not inferred from a firmware block's size. **Component BIN**
  saves an incomplete controller component with a `-component` suffix; it is not
  a complete chip image. The details panel explains the missing layout or data.
- **Download BIN** on other rows saves that region's exact bytes. Regions
  found inside supported compression are decoded before export; their offsets
  are not presented as offsets into the original file.
- **Export all ZIP** exports regions and available EC/PD flash images, for example `BIOS/BIOS.bin`,
  `EC/EC.bin` and `USB-PD/USB-PD.bin`. Its `tree.json` manifest records the names,
  identification evidence, source SHA-256, sizes, available original offsets
  and SHA-256 of every binary. EC/PD components without a supported complete layout
  are omitted from BIN files and listed in `EXPORT.txt` and the manifest.
  Containing regions can overlap extracted images.
- The **Details** button shows/hides the lower panel. It starts collapsed in
  smaller windows. Details show how a region was identified and a Hex/ASCII
  preview of its first 4 KiB. **Image details** shows the input's identity and
  analysis notices.

Identification uses formats and package metadata, with no board or input-filename
allowlist. Intel flash descriptors supply declared regions, including optional EC
regions. Insyde `$_IFLASH` records supply BIOS, EC, ME and other payload roles;
Dell PFS R1/R2 payloads are matched to their GUID-indexed name descriptors.
Compressed Dell firmware envelopes require matching lengths, XOR checksums,
complete zlib streams and PFS CRC-32. Nested BIOS Guard blocks are assembled
only when script and metadata ranges agree and are contiguous; available RSA
signatures are verified. No missing flash bytes are synthesized. AMI BIOS Guard
directories supply component roles and block counts, with every signed block
verified. An unreconstructed container is labeled **BIOS update package**.
AMI ROM-layout tables supply raw-area boundaries after FFS-header validation
and a unique mapping against at least two checksum-validated UEFI volumes.
The table alone never labels an area EC: controller-header validation is required.
Insyde **HFDM** flash maps identify EC areas by their format-defined region GUID,
with a valid map-header checksum and matching SHA-256 for each exported record.
The map's self-entry supplies the image origin for wrapped or cropped inputs;
without a self-entry, offsets relative to the input still require matching hashes.
Adjacent EC records with the same region ID are grouped, preserving boot tags
and padding. Separate EC areas remain separate downloads. Supported maps use
revision 0–4, entry format 0 and 84-byte entries; ambiguous mappings, truncated
records and records with nonmatching hashes are not promoted to EC downloads.
Microchip **PHCM v0** images require matching header and code SHA-256 records;
**PHCM v1** images are bounded by validated header fields. **PHCM v3** images
validate the header SHA-384, embedded-key ECDSA P-384 signatures (or unsigned
SHA-384 records), code/EC-info/authentication bounds and unencrypted entry vectors.
These file detectors
do not change the controller programming engines. HP signed EC images with the
`6187781644440101` or `618778164444F101` tag require a valid load header and an exact RSA-2048/SHA-256
signature match using the embedded public key. The signed length defines the
export, preserving the header and internal padding without rounding to a chip
capacity. A controller name such as **Nuvoton NPCE586h** is shown when present
inside the verified payload; the name is not required for detection. Duplicate
copies at different offsets remain individually exportable. This checks image
consistency, not the embedded key's vendor trust. Newer `61877816CCCC00FFFFFF0000`
images use RSA-3072/PSS SHA-384 with MGF1-SHA384 and a 48-byte salt; the complete
signed load header and payload are retained. Complete
Cypress/Infineon CCG images with CY/IF metadata are recognized as USB-PD after
range, linked code-vector and checksum validation. ITE 8051 EC images are found
using the complete power-on signature, reset/interrupt vectors and a unique
CRC-16/8005 match for the image length. Length candidates include the signature's
mirror field (`(byte 13 + 1) * 1024`) as well as common capacity sizes; the field
alone is never sufficient. Embedded mirrors export the exact CRC-covered extent,
which need not be a full chip capacity. Explicit enclosing payloads retain their
trailing data even when the CRC covers a smaller mirror. CRC-disabled ITE images require a complete
standalone input or a bounded raw UEFI/package/flash-map payload; a signature inside a
larger raw area does not establish its length. ITE **NDS32** images use the complete
ITE signature and validated PC-relative reset/interrupt vectors. Enabled CRCs are
checked against the declared mirror extent; disabled CRCs require an explicit
enclosing extent. Supported UEFI capsules and
compression are handled through `uefi_firmware` 1.17. ENE Haru images require an
explicit enclosing extent, the boot header, a valid BCD date and banked 8051
application entry. Their payload authentication is not verified, and no exact
ENE part number is inferred. The additional ENE banked boot profile validates
reset/stack setup, the boot-code branch, BCD boot header and application-bank
entry. Its application-length descriptor can bound an image within a larger
AMI reservation; no run of padding is used to infer the length. Format field
positions are relative to the controller image, independent of its BIOS location.
EC/PD drivers and arbitrary
strings are not treated as controller firmware; Platform Data is not USB-PD.

Each region has a visible **Download BIN** button in the last column. Incomplete
EC/PD components have a **Component BIN** button that saves the original component,
with its existing component-only filename and export dialog. Row buttons remain
available after filtering and are disabled while a file operation is running.

Chip BIN export currently accepts zero-based ITE images at supported flash sizes
with the complete signature/vectors and a checksum covering the whole image (or
explicitly disabled CRC). A shorter CRC also works when an Insyde EC map/iFlash
record or signed AMI component independently declares the full image: its source
container is revalidated again during export, preserving all bytes outside the CRC.
Generic ROM reservations do not supply that proof. AMI maps can mix physical and
relative addresses, and bounded NDS32 images can carry a shorter valid CRC extent.
Compal EC-ROM directories separate the declared EC image from fan/RGB/other
controller data, checking the complete directory and the controller image.
Other accepted layouts include bounded ENE Haru/banked images at supported capacities,
complete Microchip PHCM v0/v1/v3 images with valid boot tags and supported integrity records, and
CCG images with validated slot metadata/checksums and a present address-zero
bootloader vector. A 127 KiB mirror is not padded to 128 KiB; a 128 KiB checksum
inside a larger reservation does not validate the rest of that reservation.
For an unencrypted PHCM v0, digest-only PHCM v1 or authenticated PHCM v3 component, **Build with chip dump** accepts a complete
dump from the same board. It replaces exactly one firmware record at the address
specified by the base's boot tags, preserving capacity, tags and every byte outside
that record. Both inputs require valid header/code authentication and matching load address,
length, payload placement, boot configuration and (for v3) embedded keys. The v3
adapter preserves authenticated ciphertext and its encryption records; it does not
decrypt them. A recognized Dell version footer remains package metadata outside
the boot record. Ambiguous targets, damaged base headers/signatures and different layouts are rejected; the original
base file cannot be overwritten. This does not reconstruct missing data without a base.
ITE CRC mirrors also support **Build with chip dump**. A complete dump from the
same board supplies its original capacity and all bytes beyond the CRC extent.
Both images must have one matching zero-based architecture, power-on signature
configuration and validated CRC extent. Only that prefix is replaced; nonempty
configuration/other storage in the base is preserved exactly. CRC-disabled,
corrupt, differently sized or ambiguous mirrors are rejected. This operation
requires the base; it does not round a 127 KiB component up to 128 KiB.
PHCM v1 reconstruction verifies header and code/encryption-record SHA-256 digests,
preserves ciphertext and requires matching boot tags/configuration. Nonempty
v1 signatures require an external verification key and are not supported by this
adapter. The existing MEC1503 device programming path is unchanged.
OEM-specific UEFI capsule GUIDs are recognized from the standard capsule header,
exact image size and flags when parsed UEFI volumes are present. Such containers
are labeled **BIOS update package**, not a complete SPI chip image; their original
headers and component contents remain intact.

CCG CY/IF update components support the same operation: the complete same-board
dump supplies the bootloader, capacity and existing slot map. Only uniquely matched
firmware and metadata records are replaced. Other banks, unused rows and boot data
remain byte-for-byte unchanged. Unknown nonempty records and incompatible mappings
are rejected. This is a file operation and does not connect to a controller.
HP RSA/PSS components and standalone Microchip PHCM blocks do not establish a
complete flash-chip layout. For example, the corpus's 493.2 KiB HP component has
a 1,232-byte signed header and 503,808-byte code payload loaded into RAM; this does
not establish a 512 KiB chip image. No conversion for this HP layout is implemented.
HP Sure Start can keep recovery and configuration data in separate private storage;
see [HP's architecture white paper](https://h10032.www1.hp.com/ctg/Manual/c05163901.pdf).
The existing format-aware MEC1503 programming workflow is unchanged; component
extraction must not be confused with a whole-chip dump for a raw programmer.

No universal EC/PD layout exists across BIOS files. Other ITE/ENE layouts,
Nuvoton and TI blobs without a supported image format or container, encrypted contents, unsupported OEM
containers, some FMP capsules and unrecognized AMD layouts may not yield named
regions. **Not identified** does not mean absent: firmware may use an unsupported
format or live on a separate chip. An unrecognized input remains exportable as
**Unidentified image**. BIOS/ME and other non-controller exports retain their region
bounds; truncated descriptor regions are marked incomplete. No physical programming
tests were performed for the extractor's programming-layout checks.

Analysis runs in a separate cancellable process. Limits: 128 MiB input, 2 GiB
worker memory, 256 MiB parser decompression budget, 512 MiB extracted storage,
20,000 internal nodes, 48 internal nesting levels, 128 result regions, 120 seconds per analysis and
180 seconds per export. ZIP exports are limited to 1 GiB of binary contents
before compression, including overlapping enclosing regions and payloads. The original
input is preserved; exports use a snapshot and replace the chosen destination
only after successful completion. Temporary analysis data is removed when
replaced or when the application closes normally.

Validation uses generated Intel descriptors, UEFI/FFS and EFI compression,
UEFI capsules, Insyde records, Dell PFS R1/R2 name metadata/update wrappers,
PHCM v0/v1/v3 and CCG CY/IF images, malformed/truncated inputs and misleading driver names.
Generated HFDM checks cover checksums, payload hashes, changed record offsets,
wrapped/cropped images, multiple EC areas, adjacent record grouping and ignored
records. PHCM v0 checks cover different lengths, SRAM load addresses, relocated
headers, compressed payloads and corrupt/truncated digest records. NDS32 checks
reject invalid branch targets and embedded images without explicit boundaries.
ITE checks cover multiple image sizes, signature positions and enclosing offsets,
CRC corruption, truncation, compressed raw payloads and exact BIN/ZIP bytes.
Generated cases include 96/127/160/255 KiB mirror lengths, relocated images,
vectors outside the declared extent, raw FFS boundaries and preservation of
enclosing payload bytes beyond the CRC-covered extent.
The ITE detector also identified and exported 127 KiB and 128 KiB EC mirrors from
two local 32 MiB regression images, with CRCs `0x56BC` and `0xAF7E`. The 127 KiB
case was checked with an independent bitwise CRC, relocation, native GUI export
and exact BIN/ZIP comparison. The CRC/mirror-field interpretation is confirmed on
these two local images, not all ITE formats. Five public standalone EC images from
[System76 firmware-open](https://github.com/system76/firmware-open/tree/master/models)
were checked without CRC (disabled in their headers). These binary samples are
used only for local validation and are not redistributed.
One local 16 MiB Insyde image supplied two verified EC areas: 128 KiB Microchip
at offset `0` (two adjacent map records, including boot data), and 192 KiB ITE
NDS32 at `0x72A000`. Both matched their map's SHA-256 records and were exported
byte-for-byte. These offsets are validation results, not detector rules.
HP signed EC checks cover changed image offsets, lengths and load addresses,
missing model strings, corrupt/truncated headers and payloads, strict RSA padding,
invalid key/signature integers, compressed payloads and exact BIN/ZIP exports.
Local validation identified two identical 252,720-byte NPCE586h images in a
16 MiB HP dump, at `0xB8C000` and `0xDE3000`, plus one in its 8 MiB companion.
The same format and signature validation passed on the N75, N76 and N87 images
from HP SoftPaqs [SP113864](https://ftp.hp.com/pub/softpaq/sp113501-114000/sp113864.html)
and [SP113806](https://ftp.hp.com/pub/softpaq/sp113501-114000/sp113806.html).
OEM images are used locally for validation and are not redistributed.
The December 2026 expansion adds another **120 distinct laptop BIOS payloads**,
twenty new inputs each from ASUS, Acer, Dell, HP, Lenovo and MSI. The combined
corpus has **300 inputs, fifty per manufacturer**, covering model generations
from 2020 onward. All input hashes differ, including from the preceding 180.
Byte-identical Acer/ASUS aliases were excluded and replaced. Initial split labels
are retained for provenance; these inputs were inspected during development,
so this is a regression corpus, not an independent accuracy/recall benchmark.

EC was identified in **254/300** inputs; **142** contain a supported complete EC
flash layout: ASUS 49/50, Acer 50/50 and MSI 43/50. USB-PD was identified in
**34/300** inputs; **15** contain a supported complete PD flash layout.
On the same 300 inputs these counts and all EC/PD byte hashes/boundaries are
unchanged from before this round. The improvements add ITE and PHCM v1
reconstruction routes and label **82 OEM EFI capsules** as update packages.
Dell/Lenovo EC updates and HP signed EC components do not independently establish
complete chip images. Eighteen HP and twenty-eight Lenovo inputs have no supported
EC identification; that does not establish that their EC firmware is absent.

The [corpus report](BIOS_CORPUS_REPORT.txt) records results and limitations;
the [manifest](bios-corpus-manifest.json) pins download URLs and package/input
SHA-256 values. `devtools/fetch_bios_corpus.py` retrieves the local samples and
`devtools/bios_corpus.py` repeats worker analysis and BIN/ZIP checks. OEM updater
executables are unpacked as archives, never launched.
The corpus validation build (`86ab1d1683c5`) passed all **300** analyses, **1157 per-region BIN exports**,
300 original-component ZIPs and 300 programming ZIPs, matching source analysis.
All **617 automated tests** and eight earlier real-file regressions passed.
Pico firmware files were retained byte-for-byte.

Direct controller exports include **155 EC regions (142 distinct hashes)**
and **16 PD regions (9 distinct hashes)**; separate targets can share bytes.
Incomplete controller components were rejected by direct flash-BIN export and
excluded from programming ZIP contents. Forty real complete ITE images were split
at their CRC extent and reconstructed against their originals with exact equality.
Twelve real PHCM v1 components passed reconstruction in **generated tagged bases**;
these are test fixtures, not real chip backups. All 52 checks passed again through
that corpus validation build. GUI tests use temporary settings with device discovery off.
Generated cases also check changed firmware, corrupt records, incompatible or
ambiguous bases and preservation of unrelated flash bytes.

These are software format and byte-preservation checks; they do not establish
physical programming success or cross-board compatibility. The HP signed
components around 493 KiB still have no supported complete chip reconstruction.
Signed PHCM v1 records requiring an external verification key are not rebuilt.
Supported reconstruction requires a complete dump from the same board/controller;
the application does not invent missing boot data or round to a guessed capacity.

PFS targets and versions are retained in display labels; distinct payloads with
the same descriptor are numbered as variants, and identical bytes are marked
without losing their separate targets or locations. CCG update records can omit
the flash bootloader or a metadata row. Such exports keep the exact declared
record bytes; the linked controller address never causes preceding package
bytes to be prepended. Corpus checks also assert that a PD export stays inside
one declared PFS payload. This corrects the earlier oversized Dell PD exports;
the previous byte-copy checks alone did not establish their container boundaries.
ROM maps can reserve more space than an EC image occupies. A validated ITE CRC
extent takes precedence over a generic raw-area reservation; an explicit EC
payload from an update package or EC-specific flash map retains its declared bytes.
Tests cover exact region BIN/ZIP contents, checksums, filename independence,
cancellation, timeout, failed worker startup and source-file preservation.
Windows previews use isolated settings at 1040×790 and 840×560. A 4 MiB x64 OVMF image
from [retrage's EDK2 nightly builds](https://retrage.github.io/edk2-nightly/)
is also used for software validation; its SHA-256 is
`239d8d7aedebe72a36bd26a20e62f2d0dd679edffb051426260af9695532a29d`.
These are software/file tests, not physical flashing validation. The OVMF
sample is not included in Spark or the source repository.
