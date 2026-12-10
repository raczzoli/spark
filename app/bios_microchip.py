# SPDX-License-Identifier: GPL-2.0-or-later
"""Microchip PHCM flash layouts and preservation-based reconstruction.

Boot-tag addresses and ROM header lengths supply the mapping. A component never
supplies the capacity: reconstruction requires an existing complete flash image
and preserves every byte outside the uniquely matched firmware record.
"""
from dataclasses import dataclass
import hashlib
import struct

from .mec_image import tag_offsets


@dataclass(frozen=True)
class V0Layout:
    load: int
    entry: int
    payload: int
    length: int

    @property
    def end(self):
        return self.payload + self.length + 64


def parse_v0(data):
    if len(data) < 128 or data[:5] != b'PHCM\0' or data[6] != 0:
        raise ValueError('A complete unencrypted PHCM v0 component is required.')
    load, entry = struct.unpack_from('<II', data, 8)
    length = int.from_bytes(data[16:18], 'little') * 64
    payload = int.from_bytes(data[20:24], 'little')
    layout = V0Layout(load, entry, payload, length)
    if (payload < 128 or payload % 64 or not length or layout.end > len(data) or
            not load or load % 4 or load + length > 0x100000000 or
            not entry & 1 or not load <= entry - 1 < load + length):
        raise ValueError('Invalid or truncated PHCM v0 image bounds/load addresses.')
    if data[64:128] != hashlib.sha256(data[:64]).digest() + bytes(32):
        raise ValueError('The PHCM v0 header SHA-256 does not match.')
    digest = hashlib.sha256(memoryview(data)[payload:payload + length]).digest()
    if data[layout.end - 64:layout.end] != digest + bytes(32):
        raise ValueError('The PHCM v0 firmware SHA-256 does not match.')
    return layout


def tagged_v0(data):
    if len(data) not in {kib * 1024 for kib in (64, 128, 256, 512, 1024)}:
        raise ValueError('Select a complete Microchip flash dump at its original chip capacity.')
    records = [(offset, parse_v0(memoryview(data)[offset:])) for offset in tag_offsets(data)]
    ordered = sorted(records)
    if any(offset + layout.end > following for (offset, layout), (following, _) in
           zip(ordered, ordered[1:])):
        raise ValueError('The Microchip boot images overlap.')
    return records


def can_rebuild(data, role):
    # This is only an action hint. The worker revalidates the full source and
    # base, their hashes, mapping, geometry and uniqueness before writing.
    return role == 'EC' and ((len(data) >= 128 and data[:5] == b'PHCM\0' and data[6] == 0) or
                             (len(data) >= 160 and data[:5] == b'PHCM\1' and
                              not data[6] & 0x40 and data[96:160] == bytes(64)) or
                             (len(data) >= 320 and data[:5] == b'PHCM\3'))


def rebuild_v0(component, base):
    incoming = parse_v0(component)
    if component[incoming.end:].strip(b'\xff'):
        raise ValueError('The component contains additional data outside its PHCM record.')
    records = tagged_v0(base)
    matches = []
    for offset, existing in records:
        header = base[offset:offset + 64]
        if ((existing.load, existing.payload, existing.length) ==
                (incoming.load, incoming.payload, incoming.length) and
                header[5:8] == component[5:8] and header[24:64] == component[24:64]):
            matches.append(offset)
    if len(matches) != 1:
        raise ValueError('The base dump must contain exactly one matching boot-image location. '
                         'Different geometry or multiple possible targets cannot be chosen automatically.')
    offset = matches[0]
    result = base[:offset] + component[:incoming.end] + base[offset + incoming.end:]
    tagged_v0(result)
    return result


@dataclass(frozen=True)
class V3Layout:
    load: int
    entry: int
    payload: int
    length: int
    encrypted: bool

    @property
    def end(self):
        # EC info (128), optional encryption-key header (128), cosignature
        # (96), then SHA-384/ECDSA trailer (160).
        return self.payload + self.length + 384 + (128 if self.encrypted else 0)


def parse_v3(data):
    from .bios_crypto import verify_p384
    if len(data) < 320 or data[:5] != b'PHCM\3':
        raise ValueError('A complete PHCM v3 component is required.')
    load, entry = struct.unpack_from('<II', data, 8)
    length = int.from_bytes(data[16:18], 'little') * 128
    payload = int.from_bytes(data[20:24], 'little')
    layout = V3Layout(load, entry, payload, length, bool(data[6] & 128))
    if (payload < 320 or payload % 64 or not length or layout.end > len(data) or
            layout.end > 1024 * 1024 or not load or load % 4 or load + length > 0x100000000 or
            not entry & 1 or not load <= entry - 1 < load + length or data[18:20] != bytes(2)):
        raise ValueError('Invalid or truncated PHCM v3 image bounds/load addresses.')
    header_digest = hashlib.sha384(data[:176]).digest()
    if data[176:224] != header_digest:
        raise ValueError('The PHCM v3 header SHA-384 does not match.')
    trailer = layout.end - 160
    code_digest = hashlib.sha384(memoryview(data)[payload:trailer]).digest()
    key = bytes(data[80:176])
    if key != bytes(96):
        if (not verify_p384(header_digest, key, bytes(data[224:320])) or
                not verify_p384(code_digest, key, bytes(data[trailer + 48:trailer + 144])) or
                data[trailer:trailer + 48] not in (bytes(48), code_digest)):
            raise ValueError('The PHCM v3 header/firmware ECDSA signature does not match its embedded key.')
    elif data[6] & 0xC0 or data[trailer:trailer + 48] != code_digest:
        raise ValueError('The PHCM v3 firmware authentication record does not match.')
    if not layout.encrypted:
        stack, reset = struct.unpack_from('<II', data, payload)
        if not stack or stack % 4 or reset != entry:
            raise ValueError('The PHCM v3 code vectors do not match its load header.')
    return layout


def tagged_v3(data):
    if len(data) not in {kib * 1024 for kib in (64, 128, 256, 512, 1024)}:
        raise ValueError('Select a complete Microchip flash dump at its original chip capacity.')
    records = [(offset, parse_v3(memoryview(data)[offset:])) for offset in tag_offsets(data)]
    ordered = sorted(records)
    if any(offset + layout.end > following for (offset, layout), (following, _) in zip(ordered, ordered[1:])):
        raise ValueError('The Microchip boot images overlap.')
    return records


def rebuild_v3(component, base):
    incoming = parse_v3(component)
    tail = component[incoming.end:]
    # Dell's EC version footer is a separate 16-byte record after the ROM
    # authentication trailer: revision, 0x87654321 tag, version, erased word.
    # It is package metadata, not part of the authenticated boot image.
    version_footer = (len(tail) == 16 and tail[:8] == bytes.fromhex('0000000121436587') and
                      tail[12:] == b'\xff' * 4)
    if tail.strip(b'\xff') and not version_footer:
        raise ValueError('The component contains data outside its authenticated PHCM record.')
    records = tagged_v3(base)
    matches = []
    for offset, existing in records:
        header = base[offset:offset + 176]
        if ((existing.load, existing.payload, existing.length, existing.encrypted) ==
                (incoming.load, incoming.payload, incoming.length, incoming.encrypted) and
                header[5:8] == component[5:8] and header[24:176] == component[24:176]):
            matches.append(offset)
    if len(matches) != 1:
        raise ValueError('The base dump must contain exactly one matching authenticated boot-image location. '
                         'Different geometry, keys or multiple possible targets cannot be chosen automatically.')
    offset = matches[0]
    result = base[:offset] + component[:incoming.end] + base[offset + incoming.end:]
    tagged_v3(result)
    return result


@dataclass(frozen=True)
class V1Layout:
    load: int
    entry: int
    payload: int
    length: int
    encrypted: bool

    @property
    def end(self):
        return self.payload + self.length + 96 + (64 if self.encrypted else 0)


def parse_v1(data):
    from .mec_image import parse_header
    header = parse_header(data, len(data))
    load, entry = struct.unpack_from('<II', data, 8)
    layout = V1Layout(load, entry, header.payload, header.length, header.encrypted)
    trailer = layout.end - 96
    if data[64:96] != hashlib.sha256(data[:64]).digest():
        raise ValueError('The PHCM v1 header SHA-256 does not match.')
    if data[trailer:trailer + 32] != hashlib.sha256(data[layout.payload:trailer]).digest():
        raise ValueError('The PHCM v1 code/encryption-record SHA-256 does not match.')
    # PHCM v1 signing keys are external to this record. Digest verification
    # alone must never be reported as validation of a nonempty signature.
    if data[6] & 0x40 or data[96:160] != bytes(64) or data[trailer + 32:layout.end] != bytes(64):
        raise ValueError('Signed PHCM v1 needs its external verification key; this layout supports digest-only records.')
    if not layout.encrypted:
        stack, reset = struct.unpack_from('<II', data, layout.payload)
        if not stack or stack % 4 or reset != entry:
            raise ValueError('The PHCM v1 code vectors do not match its header.')
    return layout


def tagged_v1(data):
    if len(data) not in {kib * 1024 for kib in (64, 128, 256, 512, 1024)}:
        raise ValueError('Select a complete Microchip flash dump at its original chip capacity.')
    records = [(offset, parse_v1(memoryview(data)[offset:])) for offset in tag_offsets(data)]
    ordered = sorted(records)
    if any(offset + layout.end > following for (offset, layout), (following, _) in zip(ordered, ordered[1:])):
        raise ValueError('The Microchip boot images overlap.')
    return records


def rebuild_v1(component, base):
    incoming = parse_v1(component)
    tail = component[incoming.end:]
    footer = (len(tail) == 16 and tail[:8] == bytes.fromhex('0000000121436587') and tail[12:] == b'\xff' * 4)
    if tail.strip(b'\xff') and not footer:
        raise ValueError('The component contains data outside its PHCM record.')
    matches = [offset for offset, old in tagged_v1(base)
               if (old.load, old.payload, old.length, old.encrypted) ==
                  (incoming.load, incoming.payload, incoming.length, incoming.encrypted)
               and base[offset + 5:offset + 8] == component[5:8]
               and base[offset + 24:offset + 64] == component[24:64]]
    if len(matches) != 1:
        raise ValueError('The base must have exactly one matching PHCM v1 boot record and configuration.')
    offset = matches[0]
    result = base[:offset] + component[:incoming.end] + base[offset + incoming.end:]
    tagged_v1(result)
    return result
