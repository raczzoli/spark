# SPDX-License-Identifier: GPL-2.0-or-later
"""Read Insyde HFDM EC declarations and verify their exact payload bytes.

Numeric layout/GUID references: UEFITool common/ffs.h and insyde_fdm.ksy.
No board identifiers, input filenames, fixed locations or chip-size guesses.
"""
from dataclasses import dataclass
import hashlib
import struct
import uuid

EC_GUID = uuid.UUID("a73ef3bf-33cc-43a9-b39c-a912c7489a57").bytes_le
MAP_GUID = uuid.UUID("f078c1a0-fc52-4c3f-be1f-d688815a62c0").bytes_le
HEADER = struct.Struct("<4sIIIBBBBQ")
ENTRY = struct.Struct("<16s16sQQI32s")
MAX_ENTRIES = 4096


@dataclass(frozen=True)
class EcRegion:
    offset: int
    size: int
    evidence: str


def ec_regions(data):
    """Yield hash-verified EC regions; coalesce adjacent records with one ID.

    An HFDM self-entry anchors offsets even when the image is wrapped/cropped.
    With no self-entry, offsets relative to the input are accepted only after
    payload hash verification. Ambiguous address mappings are not exported.
    Unknown GUIDs remain unknown; firmware-volume records stay out of the UI.
    """
    cursor = 0
    for _ in range(256):
        marker = data.find(b"HFDM", cursor)
        if marker < 0:
            break
        cursor = marker + 4
        if marker + HEADER.size > len(data):
            continue
        _, size, first, stride, form, revision, extensions, _, base = HEADER.unpack_from(data, marker)
        if (revision > 4 or form != 0 or stride != ENTRY.size or
                not HEADER.size + extensions * 4 <= first < size or
                marker + size > len(data) or (size - first) % stride or
                (size - first) // stride > MAX_ENTRIES or
                sum(data[marker:marker + HEADER.size]) & 255):
            continue
        entries = [ENTRY.unpack_from(data, offset)
                   for offset in range(marker + first, marker + size, stride)]
        # Ignore disabled entries and invalid/overflowing address ranges.
        entries = [e for e in entries if not e[4] & 2 and e[3] and
                   base + e[2] + e[3] <= 0x10000000000000000]
        ec = sorted((e for e in entries if e[0] == EC_GUID), key=lambda e: e[2])
        if not ec:
            continue
        origins = {marker - e[2] for e in entries if e[0] == MAP_GUID and e[3] >= size}
        if not origins:
            origins = {0}
        if len(origins) > 16:
            continue
        mappings = []
        for origin in sorted(origins):
            verified = []
            for entry in ec:
                _, region_id, relative, length, _, digest = entry
                start = origin + relative
                if start < 0 or start + length > len(data):
                    continue
                if hashlib.sha256(memoryview(data)[start:start + length]).digest() == digest:
                    verified.append((start, length, region_id))
            if verified:
                mappings.append(verified)
        if len(mappings) != 1:
            continue
        groups = []
        for start, length, region_id in mappings[0]:
            if groups and groups[-1][0] + groups[-1][1] == start and groups[-1][2] == region_id:
                groups[-1][1] += length
                groups[-1][3] += 1
            else:
                groups.append([start, length, region_id, 1])
        for start, length, _, count in groups:
            yield EcRegion(start, length,
                           f"Insyde HFDM revision {revision}; header checksum and SHA-256 of "
                           f"{count} EC record(s) verified. EC role and exact boundaries are declared "
                           "by the flash map. Adjacent records with the same region ID are exported "
                           "together, preserving boot tags and padding.")
