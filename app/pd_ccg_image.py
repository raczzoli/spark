# SPDX-License-Identifier: GPL-2.0-or-later
"""CCG firmware-region images and the documented CY/IF metadata layouts.

References: upstream fwupd CCGx metadata header, Infineon PMG1 boot metadata.
No silicon ID restrictions. Bootloader and supervisory rows are never images.
"""
from dataclasses import dataclass
import binascii
from .pd import PDError


@dataclass(frozen=True)
class CCGSlot:
    number: int
    address: int
    sequence_offset: int
    sequence: int
    start: int
    size: int
    checksum: int
    crc: bool


def metadata_slot(row, address, number, row_size):
    """Return a recognized valid header, without trusting its bounds/checksum."""
    base = row_size - 64
    if row[base + 22:base + 24] == b"YC":  # Little-endian 0x4359.
        start = (int.from_bytes(row[base + 5:base + 7], "little") + 1) * row_size
        return CCGSlot(number, address, base + 28,
                       int.from_bytes(row[base + 28:base + 32], "little"), start,
                       int.from_bytes(row[base + 9:base + 13], "little"), row[base], False)
    base = row_size - 128
    if base >= 0 and row[base + 86:base + 88] == b"FI":  # Little-endian 0x4946.
        return CCGSlot(number, address, base + 20,
                       int.from_bytes(row[base + 20:base + 24], "little"),
                       int.from_bytes(row[base:base + 4], "little"),
                       int.from_bytes(row[base + 4:base + 8], "little"),
                       int.from_bytes(row[base + 88:base + 92], "little"), True)
    return None


def validate_image(image, start, capacity, row_size):
    """Accept a region dump or full flash file; validate every marked firmware."""
    if len(image) == capacity:
        image = image[start:]
    if len(image) != capacity - start:
        raise PDError(f"CCG image must contain {capacity - start} firmware-region bytes or {capacity} full-flash bytes")
    slots = []
    for number, address in ((1, capacity - row_size), (2, capacity - 2 * row_size)):
        offset = address - start
        slot = metadata_slot(image[offset:offset + row_size], address, number, row_size)
        if slot is None:
            continue
        if slot.size <= 0 or slot.start < start or slot.start + slot.size > capacity - 2 * row_size:
            raise PDError(f"CCG firmware {number} has an invalid address range")
        body = image[slot.start - start:slot.start - start + slot.size]
        checksum = binascii.crc32(body) & 0xFFFFFFFF if slot.crc else (-sum(body)) & 255
        if checksum != slot.checksum:
            raise PDError(f"CCG firmware {number} checksum does not match its metadata")
        slots.append(slot)
    if not slots:
        raise PDError("No supported CCG firmware metadata found in the image (CY or IF)")
    if len(slots) == 2 and max(s.start for s in slots) < min(s.start + s.size for s in slots):
        raise PDError("CCG firmware images overlap")
    return bytes(image), tuple(slots)
