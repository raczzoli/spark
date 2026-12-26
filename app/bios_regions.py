# SPDX-License-Identifier: GPL-2.0-or-later
"""Identify useful firmware regions, independently of board/file names.

The UEFI tree is an analysis aid, not the result shown to the user. A name in a
driver, a GUID string, a generic ARM vector or a common image size is never
sufficient to label a blob EC/PD. Boundaries come from a descriptor, a package
record or a validated controller image format.
"""
from __future__ import annotations

from dataclasses import dataclass
import binascii
import hashlib
import re
import struct

from .bios import Span
from .bios_fdm import ec_regions as fdm_ec_regions
from .bios_containers import rsa_pss_sha384, valid_pfs
from .mec_image import parse_header, HEADER_SIZE
from .pd_ccg_image import metadata_slot

MAX_MATCHES = 4096


@dataclass
class Region:
    role: str
    format: str
    span: Span
    evidence: str
    priority: int = 2
    label: str = ""


def subspan(span, offset, size):
    if offset < 0 or size <= 0 or offset + size > span.size:
        raise ValueError("Invalid firmware region bounds.")
    return Span(span.offset + offset, size,
                span.source_offset + offset if span.source_offset is not None else None, span.space)


def positions(data, signature):
    offset = 0
    for _ in range(MAX_MATCHES):
        offset = data.find(signature, offset)
        if offset < 0:
            break
        yield offset
        offset += len(signature)


def contains(outer, inner):
    if outer.source_offset is not None and inner.source_offset is not None:
        return outer.source_offset <= inner.source_offset and (
            inner.source_offset + inner.size <= outer.source_offset + outer.size)
    return outer.offset <= inner.offset and inner.offset + inner.size <= outer.offset + outer.size


def capsule_header(data):
    """Standard EFI_CAPSULE_HEADER, including OEM-specific capsule GUIDs."""
    if len(data) < 28 or data[:16] in (bytes(16), b'\xff' * 16):
        return None
    header, flags, size = struct.unpack_from('<III', data, 16)
    if (not 28 <= header < len(data) or header % 4 or size != len(data) or
            flags & 0xfff80000 or (flags & 0x60000 and not flags & 0x10000)):
        return None
    return header, flags


def microchip_images(data, span):
    for start in positions(data, b'PHCM\3'):
        from .bios_microchip import parse_v3
        try:
            layout = parse_v3(memoryview(data)[start:])
        except ValueError:
            continue
        yield Region('EC', 'Microchip PHCM v3', subspan(span, start, layout.end),
                     'PHCM v3 load/entry addresses, image bounds and SHA-384 header verified. '
                     'Header and complete firmware authentication verified against the embedded P-384 key '
                     '(or SHA-384 for an unsigned image); vendor key trust is not established. '
                     'The exact authenticated record includes its EC-info, encryption and signature trailers.')
    # PHCM v0 uses a 64-byte header and SHA-256 + 32 zero bytes for both
    # digest records. This is a read-only format adapter, not MEC1503's
    # programming parser: load addresses vary across Microchip SRAM layouts.
    for start in positions(data, b"PHCM\x00"):
        from .bios_microchip import parse_v0
        try:
            end = parse_v0(memoryview(data)[start:]).end
        except ValueError:
            continue
        yield Region("EC", "Microchip PHCM v0", subspan(span, start, end),
                     "Microchip PHCM v0 header and code SHA-256 digests verified; "
                     "load/entry relationship, payload alignment and complete digest trailer validated. "
                     "The validated image extent covers the header, code and digest records.")
    for start in positions(data, b"PHCM\x01"):
        try:
            layout = parse_header(data[start:start + HEADER_SIZE], len(data) - start)
        except ValueError:
            continue
        # Exact ROM-declared header + payload + authentication extent. Do not
        # invent a chip-capacity boundary or replace intervening bytes with FF.
        yield Region("EC", "Microchip PHCM v1", subspan(span, start, layout.end),
                     "Microchip PHCM v1 header; code load/entry addresses, payload alignment, "
                     "length and authentication trailer bounds validated.")


def microchip_flash_images(data, span, bounded=False):
    if not bounded:
        return
    from .bios_microchip import tagged_flash
    version, records = tagged_flash(data)
    if records:
        yield Region('EC', f'Microchip tagged PHCM v{version} flash', span,
                     f'{len(records)} boot image(s) mapped by CRC-8-validated boot tags; '
                     'header and firmware authentication, full bounds and nonoverlap verified. '
                     'The original flash image, including tags and all intervening bytes, is preserved.', 3)


def insyde_fdm_regions(data, span):
    for record in fdm_ec_regions(data):
        yield Region("EC", "Insyde Flash Device Map", subspan(span, record.offset, record.size),
                     record.evidence, 4)


def hp_ec_images(data, span):
    """HP signed EC tag, with a bounded RSA-2048/SHA-256 image.

    Layout observed in official N75/N76/N87 images: 8-byte tag, three
    little-endian 256-byte RSA records (key, key signature, image signature),
    40-byte signed load header, then the declared payload. The image signature
    covers the load header and payload, including any padding within its length.
    This verifies internal consistency, not the embedded key's vendor trust.
    """
    header_size = 0x330
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420")
    for start in positions(data, bytes.fromhex("618778164444")):
        header = data[start:start + header_size]
        if len(header) != header_size or header[6] not in (0x01, 0xF1) or header[7] != 1:
            continue
        flags, load, entry, length = struct.unpack_from("<4I", header, 0x308)
        end = start + header_size + length
        if (flags or header[0x318:] != bytes(24) or length < 1024 or
                end > len(data) or not load or load % 4 or
                load + length > 0x100000000 or not load <= (entry & ~1) < load + length):
            continue
        modulus = int.from_bytes(header[8:0x108], "little")
        signature = int.from_bytes(header[0x208:0x308], "little")
        if modulus.bit_length() != 2048 or not modulus & 1 or not 0 < signature < modulus:
            continue
        signed = memoryview(data)[start + 0x308:end]
        digest = hashlib.sha256(signed).digest()
        expected = b"\x00\x01" + b"\xff" * 202 + b"\x00" + digest_info + digest
        if pow(signature, 65537, modulus).to_bytes(256, "big") != expected:
            continue
        # A model string only refines the label AFTER format/signature validation.
        # It never determines whether an EC exists, its start or its length.
        labels = set(re.findall(rb"\bNPCE[0-9]{3}[A-Za-z0-9]{0,8}\b",
                                data[start + header_size:end]))
        family = ("Nuvoton " + next(iter(labels)).decode("ascii") if len(labels) == 1
                  else "HP signed EC")
        yield Region("EC", family, subspan(span, start, end - start),
                     "HP signed EC image; RSA-2048/SHA-256 signature matches the embedded key "
                     "over the load header and complete declared payload. "
                     f"Payload: {length:,} bytes; header: {header_size:,} bytes; "
                     f"load: 0x{load:08X}; entry: 0x{entry:08X}. "
                     "Export preserves the signed image, including its header and internal padding. "
                     "The embedded key's vendor trust is not checked.")
    # Newer signed EC images use a 12-byte tag, three RSA-3072 records and
    # a 68-byte load header. Offsets below are fields in that format, never
    # absolute positions or board-specific EC sizes.
    for start in positions(data, bytes.fromhex("61877816CCCC00FFFFFF0000")):
        header = data[start:start + 0x4D0]
        if len(header) != 0x4D0:
            continue
        flags, load, entry, length = struct.unpack_from('<4I', header, 0x48C)
        end = start + 0x4D0 + length
        if (flags or length < 1024 or end > len(data) or not load or load % 4 or
                load + length > 0x100000000 or not load <= (entry & ~1) < load + length):
            continue
        if not rsa_pss_sha384(memoryview(data)[start + 0x48C:end], header[12:396], header[780:1164]):
            continue
        yield Region("EC", "HP signed EC", subspan(span, start, end - start),
                     "HP signed EC image; RSA-3072/PSS SHA-384 signature matches the embedded key "
                     "over the load header and complete declared payload (MGF1-SHA384, 48-byte salt). "
                     f"Payload: {length:,} bytes; header: 1,232 bytes; "
                     f"load: 0x{load:08X}; entry: 0x{entry:08X}. "
                     "Export preserves the signed header and internal padding. "
                     "The embedded key's vendor trust is not checked.")


def _ite_crc_table():
    table = []
    for byte in range(256):
        value = byte << 8
        for _ in range(8):
            value = ((value << 1) ^ (0x8005 if value & 0x8000 else 0)) & 0xFFFF
        table.append(value)
    return tuple(table)


_ITE_CRC_TABLE = _ite_crc_table()
ITE_IMAGE_SIZES = tuple(kib * 1024 for kib in (64, 128, 192, 256, 512, 768, 1024))


def ite_bounded_size(size):
    return 1024 <= size <= ITE_IMAGE_SIZES[-1] and size % 1024 == 0


def ite_crc16(data, value=0xFFFF):
    """MSB-first polynomial 0x8005; the 16-byte power-on signature is excluded."""
    for byte in data:
        value = ((value << 8) & 0xFFFF) ^ _ITE_CRC_TABLE[(value >> 8) ^ byte]
    return value


def _ite_vectors(data, start, signature_offset, size=None):
    # 8051 reset LJMP and interrupt vectors establish the image base. The ITE
    # signature can sit at any 16-byte boundary from +0x40 through +0xF0.
    # Neither a run of A5 bytes nor the text "ITE" establishes a firmware image.
    end = len(data) if size is None else start + size

    def jump(address):
        if data[start + address] != 0x02:
            return False
        target = int.from_bytes(data[start + address + 1:start + address + 3], "big")
        return (3 <= target < 0x8000 and start + target < end and
                not signature_offset <= target < signature_offset + 16 and
                data[start + target] != 0xFF)

    if not jump(0):
        return False
    return sum(data[start + address] == 0x32 or jump(address)
               for address in (3, 11, 19, 27, 35)) >= 2


def _ite_nds32_vectors(data, start, signature_offset, size=None):
    # Andes J: big-endian opcode 0x48, signed imm24 shifted left by one,
    # relative to the instruction address (Andes ISA / GNU nds32 opcode map).
    end = len(data) if size is None else start + size
    for address in range(0, 32, 4):
        instruction = data[start + address:start + address + 4]
        if len(instruction) != 4 or instruction[0] != 0x48:
            return False
        target = address + int.from_bytes(instruction[1:], "big", signed=True) * 2
        if (target < 32 or start + target >= end or
                signature_offset <= target < signature_offset + 16 or data[start + target] == 255):
            return False
    return True


def ite_images(data, span, bounded=False, *, preserve_payload=True):
    """ITE EC images, with CRC-established or explicit container bounds.

    Hardware signature placement/anchors follow System76's public ITE source.
    A mirror-length candidate is (signature[13] + 1) KiB. This interpretation
    and the CRC layout were checked against 127/128 KiB mirrors in SPI images;
    the field alone is never sufficient. Legacy capacity candidates remain
    available for layouts with a different interpretation of that byte.
    A CRC extent is not necessarily the complete controller storage. Preserve
    an explicit enclosing payload; otherwise export only the validated extent.
    A generic reserved ROM area is only an upper bound: callers must disable
    payload preservation when the map does not declare that entire area as EC.
    CRC-disabled images require an exactly bounded input/UEFI/package payload.
    """
    for marker in positions(data, b"\xA5" * 6):
        header = data[marker:marker + 16]
        if (len(header) != 16 or header[6] & 0xFC != 0xA4 or
                header[8:10] != b"\x85\x12" or header[12] != 0xAA or header[14:] != b"\x55\x55"):
            continue
        candidates = []
        for relative in range(0x40, 0x100, 16):
            start = marker - relative
            if start < 0:
                continue
            vectors, architecture = _ite_vectors, "8051"
            if not vectors(data, start, relative):
                # NDS32 requires an explicit enclosing extent. A mirror-length
                # candidate is accepted only if its CRC independently matches.
                if (not bounded or start != 0 or
                        not _ite_nds32_vectors(data, start, relative, len(data))):
                    continue
                vectors, architecture = _ite_nds32_vectors, "NDS32"
            if header[7] & 4 and header[10:12] == b"\x5A\x5A":
                if (not bounded or header[10:12] != b"\x5A\x5A" or
                        start != 0 or not ite_bounded_size(len(data)) or
                        not vectors(data, start, relative, len(data))):
                    continue
                candidates.append((start, len(data), relative, False, architecture))
                continue
            expected = int.from_bytes(header[10:12], "big")
            checksum = ite_crc16(memoryview(data)[start:marker])
            cursor = marker + 16
            sizes = sorted({*ITE_IMAGE_SIZES, (header[13] + 1) * 1024})
            for size in sizes:
                end = start + size
                if end > len(data):
                    break
                checksum = ite_crc16(memoryview(data)[cursor:end], checksum)
                cursor = end
                if checksum == expected and vectors(data, start, relative, size):
                    candidates.append((start, size, relative, True, architecture))
        # A checksum collision or multiple plausible image bases is not enough
        # information to select the correct bytes for a download.
        if len(candidates) != 1:
            continue
        start, size, relative, checked, architecture = candidates[0]
        evidence = (f"ITE power-on signature at image +0x{relative:X}; "
                    f"{architecture} reset/interrupt vectors validated. ")
        if checked:
            evidence += (f"CRC-16/8005 0x{int.from_bytes(header[10:12], 'big'):04X} matches exactly "
                         f"{size:,} bytes, excluding the 16-byte signature from the CRC calculation.")
            if bounded and preserve_payload and start == 0 and ite_bounded_size(len(data)):
                if size < len(data):
                    evidence += (f" The complete enclosing payload is {len(data):,} bytes; "
                                 "bytes after the CRC-covered extent are preserved in the export.")
                    size = len(data)
            else:
                evidence += (" Export contains the CRC-covered firmware extent; "
                             "additional controller storage is not delimited by this check.")
        else:
            evidence += ("CRC checking is disabled in this image. Export boundaries come from the complete "
                         "input or enclosing flash-map/UEFI/package payload; no size was inferred from padding.")
        yield Region("EC", f"ITE {architecture} EC", subspan(span, start, size), evidence)


def ene_images(data, span, bounded=False):
    """ENE Haru boot-header profile, only inside an explicitly delimited image.

    The boot stub jumps over its 16-byte identification header; the application
    entry is in the next 4 KiB code bank. Neither a loose ENE string nor generic
    8051 instructions can establish image boundaries or a different ENE profile.
    """
    banked = ene_banked_extent(data, bounded=bounded)
    if banked:
        yield Region('EC', 'ENE banked 8051 EC', subspan(span, 0, banked),
                     'ENE banked bootloader: reset/stack initialization, boot-code branch, BCD boot '
                     'header and application-bank entry validated. The complete original bootloader '
                     'and firmware are retained. Bounds come from the enclosing record or the ENE '
                     'application-length header; payload authentication is not verified. '
                     'No laptop model or input-file offset is used.')
        return
    if (not bounded or not ite_bounded_size(len(data)) or len(data) < 8192 or
            data[:2] != b'\x80\x0e' or data[8:16] != b'ENE Haru' or
            data[16] in (0, 0xFF) or data[0x1000] != 0x02):
        return
    target = int.from_bytes(data[0x1001:0x1003], 'big')
    # BCD build-date fields belong to the header, not a laptop model allowlist.
    date = data[4:8].hex()
    if (not date.isdecimal() or not 1 <= int(date[4:6]) <= 12 or
            not 1 <= int(date[6:8]) <= 31 or
            not 0x1003 <= target < min(len(data), 0x10000) or data[target] in (0, 0xFF)):
        return
    yield Region('EC', 'ENE Haru EC', span,
                 'ENE Haru boot-header profile: header skip, BCD date and banked 8051 application '
                 'entry validated. Exact export bounds come from the complete input or enclosing '
                 'ROM-layout/UEFI/package record. Payload checksum/signature is not verified; '
                 'no controller part number or chip capacity is inferred.')


def ene_banked_extent(data, *, bounded=False):
    """ENE's 4 KiB banked 8051 boot profile (distinct from the Haru stub).

    All positions below are fields *within this boot format*, not offsets in a
    BIOS. The boot header contains a BCD date and silicon-family text. Neither
    that text nor the MSI/OEM version string is a model allowlist. A generic
    8051 reset jump or an ENE string alone is not sufficient.

    The optional 10 21 65 4e application descriptor has a 24-bit little-endian
    application length at +13. In this profile that length excludes the 4 KiB
    boot bank. This lets a larger AMI reservation be bounded without trimming
    runs of FF/00 or assuming that the reservation is the EC's capacity.
    """
    if not bounded or len(data) < 128 * 1024 or data[0] != 2:
        return 0
    header = data[0xF80:0xF8D]
    date = header[5:9].hex()
    if (header[:4] != b'\xff\xff\0\0' or not header[4] or not date.isdecimal() or
            not 1 <= int(date[4:6]) <= 12 or not 1 <= int(date[6:8]) <= 31 or
            not header[9:12].isdigit() or header[12:13] not in (b'x', b'0')):
        return 0
    reset = int.from_bytes(data[1:3], 'big')
    if not 3 <= reset < 0xF80 - 16 or data[reset:reset + 2] != b'\x75\x81':
        return 0
    if not 0x20 <= data[reset + 2] < 0x80:
        return 0
    jump = reset + 3
    # Optional MOV DPTR,#144e; MOVX A,@DPTR; ORL A,#1; MOVX @DPTR,A.
    if data[jump:jump + 7] == b'\x90\x14\x4e\xe0\x44\x01\xf0':
        jump += 7
    boot = int.from_bytes(data[jump + 1:jump + 3], 'big')
    application = int.from_bytes(data[0x1001:0x1003], 'big')
    if (data[jump] != 2 or not 3 <= boot < 0xF80 or data[boot] in (0, 255) or
            b'\x02\x10\x00' not in data[:0xF80] or data[0x1000] != 2 or
            not 0x1003 <= application < 0x10000 or data[application] in (0, 255)):
        return 0
    size = len(data)
    if data[0x9000:0x9004] == b'\x10\x21\x65\x4e':
        size = 0x1000 + int.from_bytes(data[0x900D:0x9010], 'little')
    return size if size in (128 * 1024, 160 * 1024) and size <= len(data) else 0


IFLASH_ROLES = {"BIOSIMG": "BIOS", "EC_IMG": "EC", "ME_IMG": "Intel ME / CSME",
                "TBT_IMG": "Thunderbolt", "ISH_IMG": "Intel ISH", "IOM_IMG": "Intel IOM"}


def iflash_records(data, span):
    for offset in positions(data, b"$_IFLASH"):
        if offset + 24 > len(data):
            continue
        tag = data[offset + 8:offset + 16].strip(b"_\0").decode("ascii", errors="replace")
        total, length = struct.unpack_from("<II", data, offset + 16)
        if tag not in IFLASH_ROLES or not 0 < length <= total or offset + 24 + total > len(data):
            continue
        yield Region(IFLASH_ROLES[tag], "Insyde iFlash", subspan(span, offset + 24, length),
                     f"Insyde iFlash {tag} record; exact declared image length, excluding package padding.", 4)


INTEL_REGION_NAMES = {
    0: "Flash descriptor", 1: "BIOS", 2: "Intel ME", 3: "GbE", 4: "Platform data",
    5: "Device expansion 1", 6: "Secondary BIOS", 8: "EC", 9: "Device expansion 2",
    10: "Intel IE", 11: "10GbE 0", 12: "10GbE 1", 15: "PTT",
}


def intel_region_table(data):
    """Return declared (index, start, end) entries, or None for an invalid table.

    Use the Intel IFD layout documented by coreboot ifdtool. Keep the original
    endpoints so the tree can report missing bytes and exports can clip them.
    """
    if len(data) < 4096 or data[16:20] != b"\x5a\xa5\xf0\x0f":
        return None
    map0, map1 = struct.unpack_from("<II", data, 20)
    start = ((map0 >> 16) & 255) * 16
    ends = [v for v in ((map0 & 255) * 16, (map1 & 255) * 16,
                       ((map1 >> 16) & 255) * 16, 0xEFC) if start < v <= 4096]
    if start < 32 or not ends or min(ends) - start < 20:
        return None
    result = []
    for i in range(min(16, (min(ends) - start) // 4)):
        value, = struct.unpack_from("<I", data, start + i * 4)
        base = (value & 0x7FFF) * 4096
        end = (((value >> 16) & 0x7FFF) + 1) * 4096
        if value == 0xFFFFFFFF or base >= end or (i and value == 0):
            continue
        result.append((i, base, end))
    return result


def intel_descriptor(data, span):
    result = []
    for i, base, end in intel_region_table(data) or ():
        if base >= len(data):
            continue
        available = min(end, len(data)) - base
        note = f"Intel flash descriptor region {i}; declared range 0x{base:X}–0x{end - 1:X}."
        if end > len(data):
            note += " Truncated in this input; only available bytes are exported."
        kind = "Intel flash descriptor" + (" · incomplete" if end > len(data) else "")
        role = "Intel ME / CSME" if i == 2 else INTEL_REGION_NAMES.get(i, f"Flash region {i}")
        result.append(Region(role, kind,
                             subspan(span, base, available), note, 5))
    return result


def ccg_payload(data, span):
    """Validate an explicitly bounded CCG update payload without inventing flash bytes.

    Vendor packages can contain code plus metadata starting at a nonzero flash
    address. The metadata's linked start is not a request to prepend bytes from
    another package record. Preserve the exact declared payload, including gaps.
    """
    from .bios_ccg import payload_profiles
    profiles = payload_profiles(data)
    if not profiles:
        return None
    geometry = '; '.join(f'{row_size}-byte rows / linked start 0x{origin:X}' for row_size, origin, _ in profiles)
    return Region('USB-PD', 'Cypress / Infineon CCG update payload', span,
                  f'CCG CY/IF metadata; compatible layouts: {geometry}. '
                  'Code vectors, ranges and all marked checksums validated. '
                  'Export preserves the exact enclosing payload. Bootloader bytes and missing '
                  'flash rows are not reconstructed or taken from neighboring data.')


def ccg_images(data, span, bounded=False):
    """Find complete CCG CY/IF images using metadata, bounds, vectors and checksum.

    The CY/IF marker is 42 bytes before the end of either metadata row, for both
    supported row sizes. Candidate starts are validated against linked code
    addresses, not inferred from the marker or a device/model name alone.
    """
    if bounded:
        payload = ccg_payload(data, span)
        if payload is not None:
            yield payload
            return
    examined, accepted = set(), set()
    for marker in (b"YC", b"FI"):
        for offset in positions(data, marker):
            row_end = offset + 42
            for row_size in (128, 256):
                row_start = row_end - row_size
                if row_start < 0 or row_end > len(data):
                    continue
                row = data[row_start:row_end]
                for rows_after in (0, 1):
                    end = row_end + rows_after * row_size
                    for power in range(14, 20):
                        capacity = 1 << power
                        base = end - capacity
                        key = (base, end, row_size)
                        if base < 0 or end > len(data) or key in examined:
                            continue
                        examined.add(key)
                        slot = metadata_slot(row, capacity - (rows_after + 1) * row_size, 1, row_size)
                        if slot is None or not 1024 <= slot.size <= capacity or (
                                slot.start < row_size or slot.start % row_size or
                                slot.start + slot.size > capacity - 2 * row_size):
                            continue
                        vector_at = base + slot.start
                        stack, reset = struct.unpack_from("<II", data, vector_at)
                        if not (0x20000000 <= stack <= 0x20080000 and stack % 4 == 0 and reset & 1
                                and slot.start <= (reset & ~1) < slot.start + slot.size):
                            continue
                        valid, ranges = True, []
                        for number, address in ((1, capacity - row_size), (2, capacity - 2 * row_size)):
                            entry = metadata_slot(data[base + address:base + address + row_size], address, number, row_size)
                            if entry is None:
                                continue
                            if not (1024 <= entry.size and row_size <= entry.start and entry.start % row_size == 0
                                    and entry.start + entry.size <= capacity - 2 * row_size):
                                valid = False
                                break
                            body = data[base + entry.start:base + entry.start + entry.size]
                            checksum = binascii.crc32(body) & 0xFFFFFFFF if entry.crc else (-sum(body)) & 255
                            if checksum != entry.checksum:
                                valid = False
                                break
                            ranges.append((entry.start, entry.start + entry.size))
                        if len(ranges) == 2 and max(a for a, _ in ranges) < min(b for _, b in ranges):
                            valid = False
                        if valid and ranges and (base, end) not in accepted:
                            accepted.add((base, end))
                            yield Region("USB-PD", "Cypress / Infineon CCG", subspan(span, base, capacity),
                                         f"CCG {'IF CRC32' if slot.crc else 'CY checksum'} metadata, "
                                         f"{row_size}-byte rows; code vectors, image ranges and all marked checksums validated.")


# These are package information-record GUIDs, not board IDs or filename rules.
PFS_NAMES = {int(value, 16).to_bytes(16, "little") for value in (
    "E0717CE3A9BB25824B9F0DC8FD041960", "B033CB16EC9B45A14055F80E4D583FD3")}


def package_role(name):
    words = re.sub(r"[^A-Z0-9]+", " ", name.upper()).split()
    tokens = set(words)
    # Restrict role labels to record names describing firmware data. An update
    # executable/driver with a similar name is never offered as controller code.
    if tokens & {"DRIVER", "DXE", "PEI", "UTILITY", "UPDATER"}:
        return None
    if tokens & {"EC", "KBC"} or "EMBEDDED CONTROLLER" in " ".join(words):
        return "EC"
    if "PD" in tokens or any(re.fullmatch(r"(?:TPS659\d+[A-Z]*|CYPD\d+[A-Z]*)", t) for t in tokens):
        return "USB-PD"
    if tokens & {"ME", "CSME"}:
        return "Intel ME / CSME"
    if tokens & {"BIOS", "UEFI"}:
        return "BIOS"
    if tokens & {"THUNDERBOLT", "TBT"}:
        return "Thunderbolt"
    return None


@dataclass
class PFSPayload:
    name: str
    version: str
    guid: bytes
    span: Span


def _pfs_version(values, types):
    if len(values) != 8 or len(types) != 4 or any(t not in (0, 0x20, 0x41, 0x4E) for t in types):
        return ''
    return '.'.join(f'{v:X}' if t == 0x41 else str(v)
                    for v, t in zip(struct.unpack('<4H', values), types) if t in (0x41, 0x4E))


def pfs_payloads(data, span):
    """Complete PFS record bounds, including records without a known device role."""
    for offset in positions(data, b"PFS.HDR."):
        if offset + 32 > len(data):
            continue
        version, length = struct.unpack_from("<II", data, offset + 8)
        footer = offset + 16 + length
        if version not in (1, 2) or footer + 16 > len(data) or data[footer + 8:footer + 16] != b"PFS.FTR.":
            continue
        if struct.unpack_from("<I", data, footer)[0] != length:
            continue
        if not valid_pfs(data[offset:footer + 16]):
            continue
        entries, descriptions = [], {}
        cursor = offset + 16
        while cursor + 72 <= footer and len(entries) < 1024:
            guid = data[cursor:cursor + 16]
            revision, = struct.unpack_from("<I", data, cursor + 16)
            header_size = {1: 72, 2: 88}.get(revision)
            if header_size is None or cursor + header_size > footer:
                break
            sizes = struct.unpack_from("<4I", data, cursor + 40)
            end = cursor + header_size + sum(sizes)
            if end > footer:
                break
            start = cursor + header_size
            entries.append((guid, start, sizes[0], _pfs_version(data[cursor + 24:cursor + 32],
                                                               data[cursor + 20:cursor + 24])))
            if guid in PFS_NAMES:
                info, info_end = start, start + sizes[0]
                while info + 34 <= info_end:
                    info_version, = struct.unpack_from("<I", data, info)
                    chars, = struct.unpack_from("<H", data, info + 32)
                    if info_version != 1 or not 0 < chars <= 512 or info + 34 + chars * 2 + 2 > info_end:
                        break
                    text = data[info + 34:info + 34 + chars * 2].decode("utf-16-le", errors="replace").strip("\0 ")
                    descriptions[data[info + 4:info + 20]] = (text, _pfs_version(
                        data[info + 20:info + 28], data[info + 28:info + 32]))
                    info += 34 + chars * 2 + 2  # descriptor ends with a UTF-16 terminator
            cursor = end
        if cursor != footer:
            continue
        for guid, start, size, version in entries:
            name, described_version = descriptions.get(guid, ('', ''))
            if size:
                yield PFSPayload(name, described_version or version, guid, subspan(span, start, size))


def pfs_records(data, span, payloads=None):
    """PFS R1/R2 firmware data; preserve targets, versions and exact record bounds."""
    for payload in pfs_payloads(data, span) if payloads is None else payloads:
        start, size = payload.span.offset - span.offset, payload.span.size
        if size < 1024 or data[start:start + 2] in (b'MZ', b'VZ'):
            continue
        blob = data[start:start + size]
        ccg = (next((r for r in ccg_images(blob, payload.span, bounded=True)
                     if r.span == payload.span), None) if size <= 512 * 1024 else None)
        role = package_role(payload.name) or ('USB-PD' if ccg else None)
        if role:
            evidence = (f'Dell PFS firmware descriptor "{payload.name}"; matched by payload GUID '
                        f'{payload.guid.hex()} and declared size. Container CRC-32 verified.')
            if payload.version:
                evidence += f' Package version: {payload.version}.'
            kind = 'Dell PFS payload'
            if ccg and role == 'USB-PD':
                kind = ccg.format
                evidence += ' ' + ccg.evidence
            label = payload.name + (f' (v{payload.version})' if payload.version else '')
            yield Region(role, kind, payload.span, evidence, 4, label)
