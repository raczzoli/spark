# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded, read-only firmware containers; never execute update programs/scripts.

Numeric Dell PFS and AMI/Intel BIOS Guard layouts follow BIOSUtilities' format
definitions. Identification uses container structure and integrity records,
never a laptop model, source filename, or known location in a BIOS dump.
"""
from dataclasses import dataclass
import hashlib
import re
import struct
import zlib

MAX_DECODED = 128 * 1024 * 1024
DELL_HEADER = bytes.fromhex('EEAA761BECBB20F1E651')
DELL_FOOTER = bytes.fromhex('EEAAEE8F491BE8AE143790')


def matches(data, marker, limit=4096):
    position = 0
    for _ in range(limit):
        position = data.find(marker, position)
        if position < 0:
            break
        yield position
        position += len(marker)


def _xor(data):
    result = 0
    for byte in data:
        result ^= byte
    return result


def valid_pfs(data):
    if len(data) < 32 or data[:8] != b'PFS.HDR.':
        return False
    version, size = struct.unpack_from('<II', data, 8)
    if version not in (1, 2) or size + 32 != len(data):
        return False
    repeated, checksum = struct.unpack_from('<II', data, size + 16)
    return (repeated == size and data[-8:] == b'PFS.FTR.' and
            checksum == (zlib.crc32(memoryview(data)[16:16 + size]) ^ 0xFFFFFFFF))


def dell_streams(data, limit=MAX_DECODED):
    """Yield (envelope offset, decompressed PFS) with complete integrity checks."""
    remaining = min(limit, MAX_DECODED)
    for marker in matches(data, DELL_HEADER):
        start = marker - 5
        if start < 0 or start + 16 > len(data):
            continue
        size = struct.unpack_from('<I', data, start)[0]
        end = start + 16 + size
        header, footer = data[start:start + 16], data[end:end + 16]
        if (header[4] != 0xAA or size < 8 or len(footer) != 16 or
                _xor(header) or _xor(footer) or footer[4:15] != DELL_FOOTER or
                struct.unpack_from('<I', footer)[0] != size):
            continue
        try:
            decoder = zlib.decompressobj()
            result = decoder.decompress(memoryview(data)[start + 16:end], remaining + 1)
        except zlib.error:
            continue
        if (len(result) > remaining or not decoder.eof or decoder.unused_data or
                decoder.unconsumed_tail or not valid_pfs(result)):
            continue
        remaining -= len(result)
        yield start, result
        if remaining <= 0:
            break


def rsa_signature(data, modulus, signature, exponent=65537, signature_order='big'):
    """Check PKCS#1 SHA-256/SHA-384 against an embedded key, without vendor trust."""
    size = len(modulus)
    if size not in (256, 384) or len(signature) != size or exponent not in (3, 65537):
        return False
    key = int.from_bytes(modulus, 'little')
    value = int.from_bytes(signature, signature_order)
    if key.bit_length() != size * 8 or not key & 1 or not 0 < value < key:
        return False
    recovered = pow(value, exponent, key).to_bytes(size, 'big')
    for algorithm, prefix in (
            ('sha256', '3031300d060960864801650304020105000420'),
            ('sha384', '3041300d060960864801650304020205000430')):
        tail = bytes.fromhex(prefix) + hashlib.new(algorithm, data).digest()
        expected = b'\x00\x01' + b'\xff' * (size - len(tail) - 3) + b'\x00' + tail
        if recovered == expected:
            return True
    return False


def rsa_pss_sha384(data, modulus, signature):
    """HP's RSA-3072/PSS profile: SHA-384, MGF1-SHA384, 48-byte salt (RFC 8017)."""
    if len(modulus) != 384 or len(signature) != 384:
        return False
    key, value = int.from_bytes(modulus, 'little'), int.from_bytes(signature, 'little')
    if key.bit_length() != 3072 or not key & 1 or not 0 < value < key:
        return False
    encoded = pow(value, 65537, key).to_bytes(384, 'big')
    if encoded[-1] != 0xBC or encoded[0] & 0x80:
        return False
    masked, digest = encoded[:-49], encoded[-49:-1]
    mask = b''.join(hashlib.sha384(digest + i.to_bytes(4, 'big')).digest() for i in range(7))
    decoded = bytearray(x ^ y for x, y in zip(masked, mask))
    decoded[0] &= 0x7F
    if decoded[:-48] != bytes(286) + b'\x01':
        return False
    return hashlib.sha384(bytes(8) + hashlib.sha384(data).digest() + decoded[-48:]).digest() == digest


def pfs_entries(data):
    """Return complete PFS entry ranges only when the entire volume is valid."""
    if not valid_pfs(data):
        return []
    result, cursor, end = [], 16, len(data) - 16
    while cursor < end and len(result) < 4096:
        if cursor + 72 > end:
            return []
        revision = struct.unpack_from('<I', data, cursor + 16)[0]
        header = {1: 72, 2: 88}.get(revision, 0)
        sizes = struct.unpack_from('<4I', data, cursor + 40)
        finish = cursor + header + sum(sizes)
        if not header or finish > end:
            return []
        result.append((cursor, cursor + header, sizes))
        cursor = finish
    return result if cursor == end else []


def dell_biosguard_image(data):
    """Reassemble contiguous signed blocks using matching script/metadata ranges.

    No flash gaps are synthesized and ambiguous/overlapping ranges are rejected.
    The result is a declared update region, not necessarily a full SPI image.
    """
    entries = pfs_entries(data)
    if not entries:
        return None
    blocks, origins, signed = [], set(), 0
    for _, start, (size, signature_size, metadata_size, metadata_signature_size) in entries:
        block = biosguard_block(data, start, allow_unsigned=True)
        if block is None or metadata_size != 25 or metadata_signature_size:
            return None
        payload, length, finish = block
        if payload + length != start + size or finish != start + size + signature_size:
            return None
        signed += bool(signature_size)
        script = data[start + 48:payload]
        # A supported BGSF preamble explicitly assigns I0=offset and I2=length.
        # Validate opcodes/registers before reading operands; never execute it.
        if (len(script) < 40 or script[8:12] != b'\x51\0\0\0' or
                script[16:20] != b'\x51\0\x01\0' or script[24:28] != b'\x51\0\x02\0'):
            return None
        offset = struct.unpack_from('<I', script, 12)[0]
        address, _, declared_offset, declared_size = struct.unpack_from('<4I', data, finish)
        if (offset != declared_offset or length != declared_size or
                struct.unpack_from('<I', script, 28)[0] != length or
                address < offset or address + length > 0x100000000 or offset + length > MAX_DECODED):
            return None
        origins.add(address - offset)
        blocks.append((offset, data[payload:payload + length]))
    if len(origins) != 1:
        return None
    cursor, parts = 0, []
    for offset, blob in sorted(blocks):
        if offset != cursor:
            return None
        parts.append(blob)
        cursor += len(blob)
    return b''.join(parts), (f'{len(blocks)} BIOS Guard blocks assembled from their matching script/metadata '
                            f'offsets at flash address 0x{next(iter(origins)):08X}; no gaps or overlaps. '
                            f'PFS CRC-32 verified; {signed} of {len(blocks)} blocks carry RSA signatures, '
                            'all verified with embedded keys. Unsigned blocks retain PFS integrity checking; '
                            'vendor trust is not checked. This is the declared BIOS update region, '
                            'not necessarily a complete SPI image.')


@dataclass
class Component:
    name: str
    parameter: str
    data: bytes
    offset: int | None
    package_start: int
    package_end: int
    evidence: str


def biosguard_block(data, start, allow_unsigned=False):
    """Return the declared data range and end of one verified BIOS Guard block."""
    if start < 0 or start + 48 > len(data):
        return None
    major, minor = struct.unpack_from('<HH', data, start)
    attributes, script_major, script_minor, script_size, size = struct.unpack_from('<IHHII', data, start + 20)
    begin = start + 48
    payload = begin + script_size
    end = payload + size
    if (major != 2 or minor != 0 or script_major != 2 or script_minor != 0 or
            attributes & ~15 or script_size < 16 or script_size > 1024 * 1024 or
            script_size % 8 or not 0 < size <= MAX_DECODED or end > len(data) or
            data[begin:begin + 8] != b'\x01' + bytes(7) or data[payload - 8:payload] != b'\xff' + bytes(7)):
        return None
    if not attributes & 1:
        return (payload, size, end) if allow_unsigned else None
    if end + 8 > len(data):
        return None
    revision, algorithm = struct.unpack_from('<II', data, end)
    key_size = 256 if (revision, algorithm) == (1, 1) else (
        384 if revision in (2, 3) and algorithm in (3, 5, 6) else 0)
    finish = end + 12 + 2 * key_size
    if not key_size or finish > len(data):
        return None
    modulus = data[end + 8:end + 8 + key_size]
    exponent = struct.unpack_from('<I', data, end + 8 + key_size)[0]
    signature = data[end + 12 + key_size:finish]
    if not rsa_signature(memoryview(data)[start:end], modulus, signature, exponent):
        return None
    return payload, size, finish


def _ami_at(data, start):
    if start < 0 or start + 17 > len(data):
        return []
    header_size = struct.unpack_from('<I', data, start)[0]
    if not 17 < header_size <= 65536 or start + header_size > len(data):
        return []
    try:
        lines = data[start + 17:start + header_size].decode('ascii').splitlines()
    except UnicodeError:
        return []
    if not lines or not lines[0].startswith('AMI_BIOS_GUARD_FLASH_CONFIGURATIONS') or len(lines) > 129:
        return []
    entries = []
    for line in lines[1:]:
        match = re.fullmatch(r'\s*(\d+)\s+(/\w+)\s+(\d+)\s*;([^;\r\n]+)', line)
        if not match or not 1 <= int(match[3]) <= 1024:
            return []
        entries.append((match[4], match[2], int(match[3])))
    if not entries or sum(count for _, _, count in entries) > 4096:
        return []
    cursor, total, found = start + header_size, 0, []
    for name, parameter, count in entries:
        blocks = []
        for _ in range(count):
            block = biosguard_block(data, cursor)
            if block is None:
                return []
            offset, size, cursor = block
            total += size
            if total > MAX_DECODED:
                return []
            blocks.append((offset, data[offset:offset + size]))
        payload = b''.join(blob for _, blob in blocks)
        found.append(Component(name, parameter, payload, blocks[0][0] if count == 1 else None,
                               start, 0, f'AMI BIOS Guard component {name!r}, parameter {parameter}; '
                               f'{count} declared data block(s). Each block header, script and data '
                               'verified with its embedded RSA key; vendor trust is not checked. '
                               'Multi-block components retain their declared file order.'))
    for component in found:
        component.package_end = cursor
    return found


def ami_components(data):
    previous_end = 0
    for marker in matches(data, b'_AMIPFAT', limit=128):
        start = marker - 8
        if start < previous_end:
            continue
        components = _ami_at(data, start)
        if components:
            previous_end = components[0].package_end
            yield from components
