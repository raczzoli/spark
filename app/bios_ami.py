# SPDX-License-Identifier: GPL-2.0-or-later
"""AMI ROM-layout bounds, independent of board names and flash locations.

Format GUID names are published in uefi_firmware's AMI GUID dictionary. The
24-byte address/offset/size/type/attributes records are cross-checked against
UEFI volume headers before any raw component is used as a controller extent.
The map supplies bounds, never an EC/PD role by itself.
"""
from collections import Counter
import struct
import uuid

from .bios_containers import matches

FILE_GUID = uuid.UUID('0dca793a-ea96-42d8-bd7b-dc7f684e38c1').bytes_le
SECTION_GUID = uuid.UUID('88a15a4f-977d-4682-b17c-da1f316c1f32').bytes_le
ENTRY = struct.Struct('<QIIII')


def volume_extents(data):
    result = []
    for marker in matches(data, b'_FVH'):
        start = marker - 40
        if start < 0 or start + 56 > len(data):
            continue
        length = struct.unpack_from('<Q', data, start + 32)[0]
        header = struct.unpack_from('<H', data, start + 48)[0]
        if (not 56 <= header <= 4096 or header % 2 or length < header or
                start + length > len(data) or data[start + 55] not in (1, 2)):
            continue
        if sum(struct.unpack_from(f'<{header // 2}H', data, start)) & 0xFFFF:
            continue
        result.append((start, length))
    return result


def raw_areas(data):
    volumes = None
    emitted = set()
    for start in matches(data, FILE_GUID, limit=128):
        header = data[start:start + 24]
        if len(header) != 24 or header[18] != 2 or header[19] & 1:
            continue
        size = int.from_bytes(header[20:23], 'little')
        state = header[23] ^ (255 if header[23] & 128 else 0)
        if (size < 92 or size > 44 + 256 * ENTRY.size or start + size > len(data) or
                not state & 4 or state & 0x18 or (sum(header) - header[17] - header[23]) & 255):
            continue
        body = data[start + 24:start + size]
        if header[19] & 0x40:
            if (sum(body) + header[17]) & 255:
                continue
        elif header[17] != 0xAA:
            continue
        if (body[3] != 0x18 or int.from_bytes(body[:3], 'little') != len(body) or
                body[4:20] != SECTION_GUID or (len(body) - 20) % ENTRY.size):
            continue
        records = list(ENTRY.iter_unpack(body[20:]))
        if not records or records[-1] != (0, 0, 0, 0, 0):
            continue
        records = records[:-1]
        if (not records or any(not size or kind not in (0, 1) or address < offset or
                address + size > 0x100000000 or offset + size > 128 * 1024 * 1024
                for address, offset, size, kind, _ in records) or
                # AMI maps may mix physical addresses and image-relative
                # addresses. The offset column remains relative in both.
                # Require one consistent nonzero physical mapping, if used.
                len({address - offset for address, offset, _, _, _ in records
                     if address != offset}) > 1):
            continue
        ordered = sorted((offset, offset + size) for _, offset, size, _, _ in records)
        if any(end > following for (_, end), (following, _) in zip(ordered, ordered[1:])):
            continue
        if volumes is None:
            volumes = volume_extents(data)
        declared_volumes = [(offset, size) for _, offset, size, kind, _ in records if kind == 0]
        votes = Counter(actual - relative for actual, length in volumes
                        for relative, size in declared_volumes if size == length)
        origins = []
        for origin, count in votes.items():
            if count < 2 or origin + ordered[0][0] < 0 or origin + ordered[-1][1] > len(data):
                continue
            anchors = [(origin + offset, size) for offset, size in declared_volumes
                       if (origin + offset, size) in volumes]
            if any(base <= start and start + len(header) + len(body) <= base + size for base, size in anchors):
                origins.append(origin)
        if len(origins) != 1:
            continue
        for _, offset, size, kind, _ in records:
            key = (origins[0] + offset, size)
            if kind == 1 and key not in emitted:
                emitted.add(key)
                yield (*key, 'AMI ROM-layout raw area; FFS header checksum, complete table, '
                             'nonoverlapping ranges and a unique mapping against at least two '
                             'checksum-validated UEFI volumes checked. Controller identity is '
                             'validated separately within these declared bounds.')
