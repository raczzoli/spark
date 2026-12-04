# SPDX-License-Identifier: GPL-2.0-or-later
"""Microchip PHCM v1 images, independent of laptop model and OEM version.

Gaps/padding are represented as FF and never written over unrelated data.
Only ROM-declared headers, firmware and authentication trailers are included.
"""
from dataclasses import dataclass
import struct
import uuid

HEADER_SIZE = 160
MAX_SPACE = 128 * 1024 * 1024
CAPSULE_GUID = uuid.UUID("61b65ccc-0116-4b62-80ed-ec5f089ae523").bytes_le


@dataclass(frozen=True)
class ImageLayout:
    payload: int
    length: int
    encrypted: bool = False

    @property
    def end(self):
        return self.payload + self.length + 96 + (64 if self.encrypted else 0)

    @property
    def span(self):
        return (self.end + 4095) & ~4095

    def validate(self, available=MAX_SPACE):
        if (self.payload < 192 or self.payload % 64 or not 0 < self.length <= 0x38000 or
                self.length % 64 or self.end > min(available, MAX_SPACE)):
            raise ValueError("Invalid Microchip firmware image bounds.")
        return self


def crc8(data):
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = ((value << 1) ^ (7 if value & 128 else 0)) & 255
    return value ^ 0x55


def parse_header(data, available=MAX_SPACE):
    if len(data) < HEADER_SIZE or data[:5] != b"PHCM\x01":
        raise ValueError("A Microchip PHCM v1 image header is required.")
    load, entry = struct.unpack_from("<II", data, 8)
    layout = ImageLayout(int.from_bytes(data[20:24], "little"),
                         int.from_bytes(data[16:18], "little") * 64,
                         bool(data[6] & 128)).validate(available)
    if (not 0xE0000 <= load < 0x118000 or layout.length > 0x118000 - load or
            not entry & 1 or not load <= entry-1 < load+layout.length):
        raise ValueError("Image load/entry addresses exceed MEC1503 code SRAM.")
    return layout


def normalise_image(data, layout=None):
    layout = layout or parse_header(data, len(data))
    if len(data) < layout.end:
        raise ValueError("Truncated Microchip firmware or authentication trailer.")
    result = bytearray(b"\xff" * layout.span)
    result[:HEADER_SIZE] = data[:HEADER_SIZE]
    result[layout.payload:layout.end] = data[layout.payload:layout.end]
    return bytes(result)


def tag_offsets(data):
    """One or two distinct valid boot tags; an absent redundant tag is normal."""
    if len(data) < 8:
        raise ValueError("Missing MEC boot tags.")
    offsets = []
    for i in (0, 4):
        if crc8(data[i:i+3]) != data[i+3]:
            continue
        offset = int.from_bytes(data[i:i+3], "little") << 8
        if offset < 256 or offset + 256 > len(data):
            raise ValueError("MEC boot tag points outside the flash dump.")
        if offset not in offsets:
            offsets.append(offset)
    if not offsets:
        raise ValueError("No valid MEC boot tags were found.")
    return tuple(offsets)


def parse_mec1503_file(data):
    """Validate file containers before opening USB; return canonical images."""
    if not data or len(data) > 2*MAX_SPACE:
        raise ValueError("Invalid MEC image file size.")
    if data[:16] == CAPSULE_GUID:
        # Optional Lenovo capsule adapter, independent of the chip engine.
        if (len(data) < 0x338 or struct.unpack_from("<I", data, 16)[0] != 0x50 or
                struct.unpack_from("<I", data, 24)[0] != len(data) or data[0x318:0x31C] != b"_EC\x01"):
            raise ValueError("Unsupported or truncated Lenovo EC capsule.")
        record, length = struct.unpack_from("<II", data, 0x31C)
        if not length or record != length+0x120 or 0x338+length+256 > len(data):
            raise ValueError("Invalid Lenovo EC capsule image length.")
        data = data[0x338:0x338+length]
    if data[:4] == b"PHCM":
        images = []
        cursor = 0
        while cursor < len(data):
            layout = parse_header(data[cursor:cursor+HEADER_SIZE], len(data)-cursor)
            images.append(normalise_image(data[cursor:cursor+layout.end], layout))
            if len(images) > 2:
                raise ValueError("More than two EC images were found in the backup.")
            cursor += layout.end
            while cursor < len(data) and data[cursor] == 255:
                cursor += 1
        return tuple(images)
    records = []
    for offset in tag_offsets(data):
        if data[offset:offset+256] == b"\xff"*256:
            continue
        layout = parse_header(data[offset:offset+HEADER_SIZE], len(data)-offset)
        records.append((offset, layout))
    if not records:
        raise ValueError("The EC headers are erased; image locations and lengths cannot be established.")
    if len(records) == 2:
        first, second = sorted(records, key=lambda item: item[0])
        if first[0]+first[1].end > second[0]:
            raise ValueError("MEC firmware image ranges overlap.")
    return tuple(normalise_image(data[o:o+layout.end], layout) for o, layout in records)


def prepare_mec1503_image(data, layouts=None):
    images = parse_mec1503_file(data)
    if layouts is None:
        return b"".join(images)
    if len(images) == 1 and len(layouts) == 2:
        images = images * 2
    if len(images) != len(layouts):
        raise ValueError("The file's image count differs from the detected EC images.")
    for image, expected in zip(images, layouts):
        if parse_header(image) != expected:
            raise ValueError("The firmware length, placement or encryption format differs from the detected EC image. "
                             "Writing it would require an unproven change to the flash layout.")
    return b"".join(images)
