# SPDX-License-Identifier: GPL-2.0-or-later
"""CCG update layouts and reconstruction using a complete matching chip dump."""
import binascii
import struct

from .pd_ccg_image import metadata_slot, validate_image
from .pd import PDError


def payload_profiles(data):
    """Return every compatible row layout; never guess between alternatives."""
    if not 1024 <= len(data) <= 512 * 1024:
        return []
    stack, reset = struct.unpack_from('<II', data)
    if not (0x20000000 <= stack <= 0x20080000 and stack % 4 == 0 and reset & 1):
        return []
    profiles = []
    for row_size in (128, 256):
        if len(data) % row_size:
            continue
        entries = []
        for number in (1, 2):
            address = len(data) - number * row_size
            entry = metadata_slot(data[address:address + row_size], address, number, row_size)
            if entry is not None:
                entries.append(entry)
        if not entries:
            continue
        first = min(entries, key=lambda e: e.start)
        origin = first.start
        if not row_size <= origin < 512 * 1024 or not origin <= (reset & ~1) < origin + first.size:
            continue
        limit = min(e.address for e in entries)
        ranges, valid = [], True
        for entry in entries:
            relative = entry.start - origin
            if (entry.start % row_size or entry.size < 1024 or relative < 0 or
                    relative + entry.size > limit):
                valid = False
                break
            body = data[relative:relative + entry.size]
            sp, pc = struct.unpack_from('<II', body)
            checksum = binascii.crc32(body) & 0xFFFFFFFF if entry.crc else (-sum(body)) & 255
            if (not 0x20000000 <= sp <= 0x20080000 or sp % 4 or not pc & 1 or
                    not entry.start <= (pc & ~1) < entry.start + entry.size or checksum != entry.checksum):
                valid = False
                break
            ranges.append((relative, relative + entry.size))
        ranges.sort()
        if valid and not any(a[1] > b[0] for a, b in zip(ranges, ranges[1:])):
            profiles.append((row_size, origin, entries))
    return profiles


def rebuild(component, base):
    from .bios_programming import inspect_image
    if not inspect_image(base, 'USB-PD').available:
        raise ValueError('The base must be a complete CCG chip dump with valid boot code and firmware checksums.')
    results = set()
    for row_size, origin, incoming in payload_profiles(component):
        try:
            _, existing = validate_image(base, 0, len(base), row_size)
        except PDError:
            continue
        result = bytearray(base)
        used, targets = [], set()
        for entry in incoming:
            matches = [e for e in existing if (e.start, e.size, e.crc) == (entry.start, entry.size, entry.crc)]
            if len(matches) != 1 or matches[0].number in targets:
                break
            target = matches[0]
            targets.add(target.number)
            relative = entry.start - origin
            result[target.start:target.start + target.size] = component[relative:relative + entry.size]
            used.append((relative, relative + entry.size))
            # Only the defined CY/IF metadata record is supplied. Preserve the
            # rest of the destination row, the bootloader and the other bank.
            length = 128 if entry.crc else 64
            source_meta = entry.address + row_size - length
            target_meta = target.address + row_size - length
            result[target_meta:target_meta + length] = component[source_meta:source_meta + length]
            used.append((source_meta, source_meta + length))
        else:
            # Do not silently drop signatures, a bootloader or other nonempty
            # records that this update-layout adapter does not understand.
            cursor = 0
            for start, end in sorted(used):
                if start < cursor or component[cursor:start].translate(None, b'\x00\xff'):
                    break
                cursor = end
            else:
                if (not component[cursor:].translate(None, b'\x00\xff') and
                        len(result) == len(base) and inspect_image(result, 'USB-PD').available):
                    results.add(bytes(result))
    if len(results) != 1:
        raise ValueError('The update must map uniquely to the existing CCG firmware slots, sizes and metadata. '
                         'An incompatible or ambiguous base dump cannot supply missing bootloader data.')
    return results.pop()
