# SPDX-License-Identifier: GPL-2.0-or-later
"""Check whether an extracted EC/PD block has a zero-based flash image layout.

No power-of-two rounding, header stripping or invented bootloader data. A file
size is a requirement for the destination chip, never a measurement of it.
Controller identity and board compatibility still come from the target board.
"""
from dataclasses import dataclass
import struct

from .bios import Span, MAX_INPUT, read_span


@dataclass(frozen=True)
class ProgrammingImage:
    available: bool
    description: str


def controller_role(name):
    return next((role for role in ("EC", "USB-PD")
                 if name == role or name.startswith(role + " ")), "")


def verified_boundary(directory, node, data):
    """Re-read the container, never trust a cached 'complete' flag or label.

    A CRC may cover less than the EC image. Only an independently delimited
    component can supply its remaining bytes; a generic ROM reservation cannot.
    """
    span = node.boundary
    if span is None or not 0 < span.size <= MAX_INPUT:
        return False
    context = read_span(directory, span)
    relative = node.span.offset - span.offset
    if node.boundary_kind == 'hfdm':
        from .bios_fdm import ec_regions
        return any(r.offset == relative and r.size == len(data) and
                   context[r.offset:r.offset + r.size] == data for r in ec_regions(context))
    if node.boundary_kind == 'iflash':
        from .bios_regions import iflash_records
        return any(r.role == 'EC' and r.span.offset == relative and r.span.size == len(data) and
                   context[relative:relative + len(data)] == data
                   for r in iflash_records(context, Span(0, len(context), None)))
    if node.boundary_kind == 'ami':
        from .bios_containers import ami_components
        # Multi-block records are reassembled from their signed source blocks;
        # they need not occupy a contiguous range in the original file.
        return any(c.data == data for c in ami_components(context))
    return False


def inspect_image(data, role, *, bounded=False):
    """Validate the actual output bytes, independently of labels/cache metadata."""
    from .bios_regions import ccg_images, ene_images, ite_images

    span = Span(0, len(data), None)
    if role == "EC":
        if data.startswith(bytes.fromhex("61877816")):
            return ProgrammingImage(False,
                "Only a signed HP EC component was found. Its header describes code loaded into RAM, "
                "not the complete chip's flash layout. The chip capacity, flash placement and other "
                "required flash contents are not established. A complete matching EC/Sure Start flash "
                "image or a supported flash-layout reconstruction is required; this component is not a chip BIN.")
        # These are file sizes accepted by the existing ITE programming path.
        # A matching reset/signature/CRC is also required; size alone is never
        # sufficient. Short mirrors (e.g. 127 KiB) must not be rounded to 128 KiB.
        if len(data) in {kib * 1024 for kib in (64, 128, 192, 256, 384, 512, 1024)}:
            images = list(ite_images(data, span, bounded=True, preserve_payload=bounded))
            if len(images) == 1 and images[0].span == span:
                return ProgrammingImage(True,
                    f"Zero-based ITE flash image, {len(data):,} bytes. Export preserves every source byte. "
                    + ("The enclosing EC record was revalidated; bytes outside the CRC extent are retained. "
                       if bounded else "") +
                    "Program from address 0 only on the matching board/controller with this flash capacity. "
                    "The file does not identify the physical chip's capacity.")
        from .bios_microchip import tagged_v0
        try:
            records = tagged_v0(data)
        except ValueError:
            records = []
        if records:
            return ProgrammingImage(True,
                f"Zero-based Microchip flash image, {len(data):,} bytes. Boot-tag CRCs, mapped PHCM v0 "
                "headers and firmware SHA-256 digests validated. All original flash bytes are retained. "
                "Program only on the matching board/controller with this flash capacity.")
        from .bios_microchip import tagged_v1, tagged_v3
        try:
            records = tagged_v1(data)
        except ValueError:
            records = []
        if records:
            return ProgrammingImage(True,
                f"Zero-based Microchip PHCM v1 flash image, {len(data):,} bytes. Boot tags, header and "
                "code/encryption-record SHA-256 digests validated. Original ciphertext, tags and all other "
                "flash bytes are preserved. Program only on the matching board/controller and flash capacity.")
        try:
            records = tagged_v3(data)
        except ValueError:
            records = []
        if records:
            return ProgrammingImage(True,
                f"Zero-based Microchip flash image, {len(data):,} bytes. Boot-tag CRCs, mapped PHCM v3 "
                "headers and complete firmware authentication validated. The embedded key's vendor trust "
                "is not established. Program only on the matching board/controller with this flash capacity.")
        if len(data) in (128 * 1024, 160 * 1024):
            images = list(ene_images(data, span, bounded=True))
            if len(images) == 1 and images[0].span == span:
                return ProgrammingImage(True,
                    f"Zero-based {images[0].format} flash image, {len(data):,} bytes. Boot header and bank entry validated; "
                    "source bytes are preserved. Program from address 0 only on the matching board/controller "
                    "with this flash capacity. The file does not identify the physical chip's capacity.")
        if data.startswith(b"PHCM"):
            from .bios_microchip import can_rebuild
            if can_rebuild(data, role):
                return ProgrammingImage(False,
                    f"PHCM v{data[4]} firmware component. Use Build with chip dump to place it at the matching "
                    "boot-tag address in a complete dump from the same board. The base supplies the chip "
                    "capacity, boot tags and other flash data; every byte outside the firmware record "
                    "is preserved. A unique matching layout and valid firmware authentication are required.")
            return ProgrammingImage(False,
                "Microchip boot firmware component. A PHCM header supplies code and authentication bounds, "
                "not a complete flash-chip dump with boot tags and all stored images. A full matching flash "
                "image is required for raw chip programming. Do not remove the authentication header or "
                "pad this component to a guessed capacity.")
        from .bios_ite import can_rebuild as ite_can_rebuild
        if ite_can_rebuild(data):
            return ProgrammingImage(False,
                "ITE checksum-validated firmware mirror. Use Build with chip dump with a complete dump "
                "from the same board/controller. The matching architecture, signature configuration and "
                "CRC extent determine the bytes replaced at address zero. The base supplies the capacity "
                "and all remaining chip data, which are preserved exactly; no padding is added.")
        return ProgrammingImage(False,
            "EC firmware was identified, but a complete zero-based flash layout was not established. "
            "A checksum extent or BIOS region size does not establish the EC chip capacity. "
            "A complete matching EC flash image or a supported layout is required for chip BIN export.")
    if role == "USB-PD":
        images = [image for image in ccg_images(data, span)
                  if image.span == span and image.format == "Cypress / Infineon CCG"]
        if len(images) == 1 and len(data) >= 8:
            from .pd_ccg_image import metadata_slot
            stack, reset = struct.unpack_from("<II", data)
            entry = reset & ~1
            starts = []
            for row_size in (128, 256):
                for number in (1, 2):
                    address = len(data) - number * row_size
                    slot = metadata_slot(data[address:address + row_size], address, number, row_size)
                    if slot and 0 < slot.start < len(data):
                        starts.append(slot.start)
            # Metadata identifies firmware slots, but does not prove that the
            # bootloader bytes exist. Check the image's address-zero vector too.
            if (0x20000000 < stack <= 0x20080000 and stack % 4 == 0 and reset & 1
                    and starts and 8 <= entry < min(starts) - 4
                    and data[entry:entry + 4] not in (bytes(4), b"\xff" * 4)):
                return ProgrammingImage(True,
                    f"Zero-based CCG flash image, {len(data):,} bytes. Boot vector and firmware metadata/checksums "
                    "validated. Program only on the matching board/controller and flash geometry. "
                    "Export preserves the bootloader, firmware slots and metadata exactly.")
        from .bios_ccg import payload_profiles
        if payload_profiles(data):
            return ProgrammingImage(False,
                "CCG update component. Use Build with chip dump with a complete dump from the same board/controller. "
                "Matching slot addresses, lengths and metadata determine placement; the bootloader, other firmware "
                "bank and all unrelated bytes are preserved. Different or ambiguous layouts are rejected.")
        return ProgrammingImage(False,
            "A complete USB-PD flash image with its bootloader and flash layout was not established. "
            "An update payload must be placed at its declared addresses by a supported updater; "
            "it cannot be written as a whole-chip BIN at address 0. Missing rows are not filled with guessed data.")
    raise ValueError("Select an EC or USB-PD region.")
