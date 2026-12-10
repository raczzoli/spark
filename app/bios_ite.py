# SPDX-License-Identifier: GPL-2.0-or-later
"""Rebuild an ITE CRC mirror using a user-supplied complete chip dump."""
from .bios import Span


def mirror(data):
    from .bios_regions import ite_images, _ite_vectors, _ite_nds32_vectors
    images = list(ite_images(data, Span(0, len(data), None), bounded=True,
                             preserve_payload=False))
    if len(images) != 1 or images[0].span.offset != 0:
        raise ValueError('One zero-based, checksum-validated ITE image is required.')
    size = images[0].span.size
    signatures = []
    for offset in range(0x40, 0x100, 16):
        h = data[offset:offset + 16]
        if (len(h) == 16 and h[:6] == b'\xa5' * 6 and h[6] & 0xfc == 0xa4 and
                h[8:10] == b'\x85\x12' and h[12] == 0xaa and h[14:] == b'\x55\x55' and
                not (h[7] & 4 and h[10:12] == b'ZZ')):
            for name, check in (('8051', _ite_vectors), ('NDS32', _ite_nds32_vectors)):
                if check(data, 0, offset, size):
                    signatures.append((offset, name, bytes(h[:10] + h[12:])))
    if len(signatures) != 1:
        raise ValueError('The ITE signature/architecture must be unique and CRC enabled.')
    return size, signatures[0]


def can_rebuild(data):
    if not 1024 <= len(data) <= 1024 * 1024:
        return False
    try:
        size, _ = mirror(data)
        return size == len(data)
    except ValueError:
        return False


def rebuild(component, base):
    from .bios_programming import inspect_image
    if len(base) not in {n * 1024 for n in (64, 128, 192, 256, 384, 512, 1024)}:
        raise ValueError('Select a complete ITE chip dump at its original supported capacity.')
    incoming, existing = mirror(component), mirror(base)
    if incoming != existing or incoming[0] != len(component) or len(component) >= len(base):
        raise ValueError('The base must have the same ITE architecture, signature configuration and CRC extent, '
                         'with the remaining original chip data present.')
    result = bytes(component) + bytes(base[len(component):])
    if mirror(result) != incoming or not inspect_image(result, 'EC', bounded=True).available:
        raise ValueError('The rebuilt ITE image failed its vector/CRC/layout checks.')
    return result
