# SPDX-License-Identifier: GPL-2.0-or-later
"""Compal EC-ROM directory, with independent controller-image validation.

Directory addresses are 4 KiB pages; lengths are KiB. These are fields within
the format, never board offsets. A directory can also contain fan tables, RGB
firmware and USB firmware: it must not be exported wholesale as the EC image.
"""
import struct

MAGIC = b'CompALEcRomTable'
ENTRY = struct.Struct('<8sBBHHH')


def ec_records(data):
    cursor = 0
    for _ in range(128):
        start = data.find(MAGIC, cursor)
        if start < 0:
            break
        cursor = start + len(MAGIC)
        if start + 32 > len(data) or data[start + 16:start + 18] != b'\0\1':
            continue
        count, table_units, pages = struct.unpack_from('<BBH', data, start + 18)
        table, limit = table_units * 128, pages * 4096
        if (not 1 <= count <= 128 or table < 32 or table + count * ENTRY.size > 4096 or
                not 4096 < limit <= 1024 * 1024 or start + limit > len(data)):
            continue
        entries = []
        for i in range(count):
            name, flags, mask, ident, page, kib = ENTRY.unpack_from(data, start + table + i * ENTRY.size)
            offset, length = page * 4096, kib * 1024
            label = name.rstrip(b'\0')
            if (not label or any(not 32 <= c < 127 for c in label) or flags not in (1, 3, 4) or
                    mask != 255 or not ident or not kib or offset < 4096 or offset + length > limit):
                break
            entries.append((offset, length, ident, label))
        if len(entries) != count or len({e[2] for e in entries}) != count:
            continue
        entries.sort()
        if any(o + size > following for (o, size, _, _), (following, _, _, _) in zip(entries, entries[1:])):
            continue
        if (max(o + size for o, size, _, _ in entries) + 4095) // 4096 != pages:
            continue
        for offset, length, ident, label in entries:
            if label == b'ECBIN' and ident == 1:
                yield start, start + offset, length
