# SPDX-License-Identifier: GPL-2.0-or-later
"""Generated container/signature fixtures; no OEM keys or firmware."""
import hashlib
import struct
import zlib

from tests.bios_fixtures import hp_ec_key, pfs_volume, volume


def dell_envelope(payload, kind=0xAA):
    compressed = zlib.compress(payload)
    def checked(data):
        value = 0
        for byte in data:
            value ^= byte
        return data + bytes([value])
    return (checked(struct.pack('<IB', len(compressed), kind) + bytes.fromhex('EEAA761BECBB20F1E651')) +
            compressed + checked(struct.pack('<I', len(compressed)) + bytes.fromhex('EEAAEE8F491BE8AE143790')))


def bg_block(payload, offset=0, signed=True, metadata_offset=None):
    script = (b'\x01' + bytes(7) + struct.pack('<4sI', b'\x51\0\0\0', offset) +
              struct.pack('<4sI', b'\x51\0\x01\0', 4096) +
              struct.pack('<4sI', b'\x51\0\x02\0', len(payload)) + b'\xff' + bytes(7))
    header = struct.pack('<HH16sIHHIIIII', 2, 0, b'GENERATED TEST', int(signed), 2, 0,
                         len(script), len(payload), 0, 0, 0)
    data = header + script + payload
    signature = b''
    if signed:
        modulus, private = hp_ec_key()
        tail = bytes.fromhex('3031300d060960864801650304020105000420') + hashlib.sha256(data).digest()
        encoded = b'\0\1' + b'\xff' * (253 - len(tail)) + b'\0' + tail
        signature = (struct.pack('<II', 1, 1) + modulus.to_bytes(256, 'little') + struct.pack('<I', 65537) +
                     pow(int.from_bytes(encoded, 'big'), private, modulus).to_bytes(256, 'big'))
    return data, signature


def ami_package(entries):
    """(name, parameter, [payload blocks]) triples."""
    config = 'AMI_BIOS_GUARD_FLASH_CONFIGURATIONS\r\n'
    config += ''.join(f'1 {parameter} {len(blocks)} ;{name}\r\n' for name, parameter, blocks in entries)
    text = config.encode('ascii')
    result = struct.pack('<II8sB', 17 + len(text), 0, b'_AMIPFAT', 0) + text
    for _, _, blocks in entries:
        for payload in blocks:
            data, signature = bg_block(payload)
            result += data + signature
    return result


def dell_bg_volume(blocks, revision=1):
    """(offset, payload, signed, metadata_offset) entries in arbitrary order."""
    result = b''
    for offset, payload, signed, metadata_offset in blocks:
        data, signature = bg_block(payload, offset, signed)
        metadata = struct.pack('<6IB', 0xFF000000 + offset, 0,
                               offset if metadata_offset is None else metadata_offset, len(payload), 4, 1, 0)
        header = bytearray(72 if revision == 1 else 88)
        struct.pack_into('<I', header, 16, revision)
        struct.pack_into('<4I', header, 40, len(data), len(signature), len(metadata), 0)
        result += header + data + signature + metadata
    return pfs_volume(result)


def ami_layout_image(payload, *, mixed=False):
    from app.bios_ami import FILE_GUID, SECTION_GUID
    # Three declared areas at variable offsets: two FVs and one raw controller.
    offset, last = 0x3000, 0x3000 + len(payload)
    entries = b''.join(struct.pack('<QIIII', (0 if mixed and kind == 1 else 0xFF000000) + off, off, size, kind, 0)
                       for off, size, kind in ((0, 8192, 0), (offset, len(payload), 1), (last, 4096, 0)))
    body = (20 + len(entries) + 24).to_bytes(3, 'little') + b'\x18' + SECTION_GUID + entries + bytes(24)
    header = bytearray(struct.pack('<16sHBB3sB', FILE_GUID, 0xAA00, 2, 0,
                                  (24 + len(body)).to_bytes(3, 'little'), 0xF8))
    header[16] = -(sum(header) - header[17] - header[23]) & 255
    return volume([bytes(header) + body], 8192) + bytes(4096) + payload + volume([], 4096)


def hp_pss_key():
    """Generated test-only RSA-3072 factors, also checked with Windows CNG."""
    p = int('e2eebc8c391ceaf478c88ac1290f1a244adc55e8d2e520a1093986af341be300'
            '8a0002062a8e1829dbe51095d1a90bc9ff57cca7b2c66c4090aac87a25cb7ade'
            '35a4721fcc297b050bf9afd66f0633eca9b95f33cd912ff736ed842406eedf40'
            '938d7f9b7942caa7d55d25901d1adf8099c7d8858f480180a33393c2541945cb'
            'f59cbe993303613e927fe12397bfb327751c02b84d6517a027aa73aff758e79c'
            'cc6ca8b5a7c7993e0db009c7fd343574093973c79b1bed9db115ae1cfd9614eb'
            , 16)
    q = int('ea896b113551ccdf1c9643d337207199a7e27a08af339c1e01357673a589cefe'
            '25ac1e9653ac889d3c81c14433b5aa3205bbf609f13abe7985cd4829d3f6b7bb'
            '2f16bc53173eb86c6347fd338b99fad58e9235cdf354a6635465eaab6f911bf3'
            'a0240200b33f878e81999b7172b9104844ba20c8f82a3a25871551c2a1d8c764'
            '802b5ab5ed0de8ea3cbeb4510c6961e0268d6fe43da40adceb891f2360823853'
            '164393e6ccdc39990eae5b7471ac4a9f709fd74d69412e5342f664e10e19b0fb'
            , 16)
    return p * q, pow(65537, -1, (p - 1) * (q - 1))


def sign_hp_pss(image, encoded=None):
    modulus, private = hp_pss_key()
    if encoded is None:
        salt = bytes(range(48))
        digest = hashlib.sha384(bytes(8) + hashlib.sha384(image[0x48C:]).digest() + salt).digest()
        clear = bytes(286) + b'\x01' + salt
        mask = b''.join(hashlib.sha384(digest + i.to_bytes(4, 'big')).digest() for i in range(7))
        masked = bytearray(a ^ b for a, b in zip(clear, mask))
        masked[0] &= 0x7F
        encoded = bytes(masked) + digest + b'\xbc'
    image[12:396] = modulus.to_bytes(384, 'little')
    image[780:1164] = pow(int.from_bytes(encoded, 'big'), private, modulus).to_bytes(384, 'little')
    return bytes(image)


def hp_pss_image(length=8192, load=0x10058000):
    image = bytearray(0x4D0 + length)
    image[:12] = bytes.fromhex('61877816CCCC00FFFFFF0000')
    struct.pack_into('<4I', image, 0x48C, 0, load, load, length)
    image[0x4D0:] = bytes(i % 251 for i in range(length))
    return sign_hp_pss(image)
