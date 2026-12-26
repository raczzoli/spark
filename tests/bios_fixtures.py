# SPDX-License-Identifier: GPL-2.0-or-later
"""Small generated firmware images; no customer/vendor blobs in tests."""
import struct
import uuid
import hashlib
import zlib

FILE_GUID = "00112233-4455-6677-8899-aabbccddeeff"


def section(data, kind=0x19):
    return (len(data) + 4).to_bytes(3, "little") + bytes([kind]) + data


def firmware_file(sections, name="ExampleDriver"):
    chunks = [section((name + "\0").encode("utf-16-le"), 0x15), *sections]
    body = b""
    for chunk in chunks:
        body += b"\x00" * (-len(body) % 4) + chunk
    header = struct.pack("<16sHBB3sB", uuid.UUID(FILE_GUID).bytes_le, 0, 7, 0,
                         (len(body) + 24).to_bytes(3, "little"), 0xF8)
    return header + body


def volume(files, size=4096):
    payload = b""
    for file in files:
        payload += b"\xff" * (-len(payload) % 8) + file
    header = struct.pack("<16s16sQ4sIHHHsB", bytes(16),
                         uuid.UUID("8c8ce578-8a3d-4f1c-9935-896185c32dd3").bytes_le,
                         size, b"_FVH", 0x0004FEFF, 72, 0, 0, b"\x00", 2)
    header += struct.pack("<IIII", 1, size, 0, 0)
    checksum = (-sum(struct.unpack("<36H", header))) & 0xFFFF
    header = header[:50] + struct.pack("<H", checksum) + header[52:]
    assert len(header) + len(payload) <= size
    return (header + payload).ljust(size, b"\xff")


def intel_image():
    image = bytearray(b"\xff" * (8 * 4096))
    image[16:20] = b"\x5a\xa5\xf0\x0f"
    # Component table at 0x30, sixteen region slots at 0x40, master table 0x80.
    struct.pack_into("<II", image, 20, 3 | (4 << 16), 8 | (10 << 16))
    for i in range(16):
        struct.pack_into("<I", image, 0x40 + i * 4, 0x00007FFF)
    for i, base, limit in ((0, 0, 0), (1, 2, 4), (2, 1, 1), (8, 6, 6)):
        struct.pack_into("<I", image, 0x40 + i * 4, base | (limit << 16))
    image[8192:8192 + 4096] = volume([firmware_file([section(b"BIOS payload")])])
    image[6 * 4096:7 * 4096] = bytes(range(256)) * 16
    return bytes(image)


def pfs_image(payload):
    header = bytearray(72)
    header[:16] = uuid.UUID(FILE_GUID).bytes_le
    struct.pack_into("<I", header, 16, 1)
    struct.pack_into("<IIII", header, 40, len(payload), 4, 0, 0)
    body = bytes(header) + payload + b"SIGN"
    return pfs_volume(body)


def microchip_image(length=0x10000):
    image = bytearray(b"\xff" * (192 + length + 96))
    image[:160] = bytes(160)
    image[:5] = b"PHCM\x01"
    struct.pack_into("<IIH", image, 8, 0xE0000, 0xE0101, length // 64)
    struct.pack_into("<I", image, 20, 192)
    image[192:] = bytes((i % 251 for i in range(length + 96)))
    return bytes(image)


def microchip_v0_image(length=0x9000, load=0xD0000, payload=128):
    """PHCM v0 hash records, following the public MEC17xx packer layout."""
    header = bytearray(64)
    header[:8] = b"PHCM\x00\x07\x00\x02"
    struct.pack_into("<IIH", header, 8, load, load + 0x101, length // 64)
    struct.pack_into("<I", header, 20, payload)
    code = bytearray((i % 251 for i in range(length)))
    struct.pack_into("<II", code, 0, 0x11C000, load + 0x101)
    return (header + hashlib.sha256(header).digest() + bytes(32) + bytes(payload - 128) +
            code + hashlib.sha256(code).digest() + bytes(32))


def microchip_v3_image(length=65536, *, encrypted=False, signed=True, seed=7):
    """Synthetic PHCM record with fixed test-only signing parameters."""
    from app.bios_crypto import G, N
    payload = 384 if encrypted else 320
    header = bytearray(payload)
    header[:8] = b'PHCM\3\x84' + bytes([(128 if encrypted else 0) | (64 if signed else 0), 3])
    struct.pack_into('<IIH', header, 8, 0xC8000, 0xC8101, length // 128)
    struct.pack_into('<I', header, 20, payload)
    code = bytearray((i * seed % 251 for i in range(length)))
    if not encrypted:
        struct.pack_into('<II', code, 0, 0x125000, 0xC8101)
    suffix = bytes(128) + (bytes(range(128)) if encrypted else b'') + bytes(96)
    trailer = bytearray(b'\xff' * 160)

    def sign(digest):
        r = G[0] % N
        s = (int.from_bytes(digest, 'big') + r) % N
        return r.to_bytes(48, 'big') + s.to_bytes(48, 'big')

    if signed:
        header[80:176] = b''.join(x.to_bytes(48, 'big') for x in G)
    header[176:224] = hashlib.sha384(header[:176]).digest()
    digest = hashlib.sha384(code + suffix).digest()
    if signed:
        header[224:320] = sign(header[176:224])
        trailer[:48] = bytes(48)
        trailer[48:144] = sign(digest)
    else:
        trailer[:48] = digest
    return bytes(header + code + suffix + trailer)


def v1_image(encrypted=False, seed=0):
    data = bytearray(microchip_image())
    if encrypted:
        data.extend(bytes(64))
        data[6] = 128
    else:
        struct.pack_into('<II', data, 192, 0x11c000, 0xe0101)
    data[400] ^= seed
    data[64:96] = hashlib.sha256(data[:64]).digest()
    data[96:160] = bytes(64)
    data[-96:-64] = hashlib.sha256(data[192:-96]).digest()
    data[-64:] = bytes(64)
    return bytes(data)


def tagged_microchip_image(component=None, size=128 * 1024, offset=0x200):
    from app.mec_image import crc8
    component = microchip_v0_image() if component is None else component
    image = bytearray(b'\xff' * size)
    tag = (offset >> 8).to_bytes(3, 'little')
    image[:4] = tag + bytes([crc8(tag)])
    image[offset:offset + len(component)] = component
    # Non-firmware data that a reconstruction must keep, byte for byte.
    image[-32:] = bytes(range(32))
    return bytes(image)


def compal_image(ec, page=3):
    from app.bios_compal import MAGIC, ENTRY
    fan_page = page + (len(ec) + 4095) // 4096
    data = bytearray(b'\xff' * ((fan_page + 1) * 4096))
    data[:16] = MAGIC
    data[16:18] = b'\0\1'
    struct.pack_into('<BBH', data, 18, 2, 2, fan_page + 1)
    data[256:272] = ENTRY.pack(b'ECBIN', 3, 255, 1, page, len(ec) // 1024)
    data[272:288] = ENTRY.pack(b'ECFAN', 1, 255, 2, fan_page, 1)
    data[page * 4096:page * 4096 + len(ec)] = ec
    data[fan_page * 4096:fan_page * 4096 + 1024] = b'T' * 1024
    return bytes(data)


def ene_banked_image(size=160 * 1024, *, descriptor=True, reset=0xF40, application=0x2345):
    image = bytearray(bytes(range(251)) * (size // 251 + 1))[:size]
    image[:3] = b'\x02' + reset.to_bytes(2, 'big')
    image[reset:reset + 6] = b'\x75\x81\x36\x02\x0c\x20'
    image[0xC20:0xC23] = b'\x02\x10\x00'
    image[0xF80:0xF8D] = bytes.fromhex('ffff00000720240918') + b'999x'
    image[0x1000:0x1003] = b'\x02' + application.to_bytes(2, 'big')
    image[application:application + 4] = b'\x90\xec\x01\xe0'
    image[0x9000:0x9010] = (b'\x10\x21\x65\x4e' + bytes(9) + (size - 0x1000).to_bytes(3, 'little')
                           if descriptor else bytes(16))
    return bytes(image)


def nds32_image(size=192 * 1024, *, crc_kib=None):
    """ITE signature and generated Andes PC-relative vector instructions."""
    image = bytearray((i % 251 for i in range(size)))
    for address in range(0, 32, 4):
        target = 0x800 + address * 2
        struct.pack_into(">I", image, address, 0x48000000 | ((target - address) // 2))
    image[0x80:0x90] = bytes.fromhex("A5 A5 A5 A5 A5 A5 A5 94 85 12 5A 5A AA AF 55 55")
    if crc_kib is not None:
        # Deliberately retain flag 0x94: OEM NDS32 images can carry a valid
        # mirror CRC even with that flag, unlike the old detector's assumption.
        image[0x8D] = crc_kib - 1
        value = 0xFFFF
        for byte in image[:0x80] + image[0x90:crc_kib * 1024]:
            value ^= byte << 8
            for _ in range(8):
                value = ((value << 1) ^ (0x8005 if value & 0x8000 else 0)) & 0xFFFF
        image[0x8A:0x8C] = value.to_bytes(2, 'big')
    return bytes(image)


def hp_ec_key():
    """Public, generated test-only RSA factors; never a vendor or production key."""
    p = int("f48bd8f158a2b18810ecba746c67559c979dc5a5e14ff07d25df718a6d860d8ec"
            "414a68d656811a1b210bb570847bbe44cc9741c8855ce6b4bd2c62cd94a77fa0"
            "11ba6f16061058d4e2e2652356f155e157da8b775d1b908bb0e93214b180fb08"
            "9fa932bfe279e860faf164934653dffe7d2d7a9afdccdcc79379b15105f3dfb", 16)
    q = int("e810b48ced7d17e890d9bae7cd8b6b2f332ef2b5098907e38863e5ffb5b3c850c"
            "bbe9e4150e1ada12a6a02299724b1717b04884278adab3d37a9769381a175fb"
            "e0d06009cd7866530e79880bfd0899d75878e714bf05c96210aaf68f4e89d7b6"
            "7aa73bb9aeda4587d65b62d178a1e31d9ca56c639130cb0b7b7e818d07054e83", 16)
    return p * q, pow(65537, -1, (p - 1) * (q - 1))


def sign_hp_ec(image, encoded=None):
    """Sign the fixture's load header and payload, or a negative-test encoding."""
    modulus, exponent = hp_ec_key()
    if encoded is None:
        digest = hashlib.sha256(image[0x308:]).digest()
        encoded = (b"\x00\x01" + b"\xff" * 202 + b"\x00" +
                   bytes.fromhex("3031300d060960864801650304020105000420") + digest)
    image[8:0x108] = modulus.to_bytes(256, "little")
    signature = pow(int.from_bytes(encoded, "big"), exponent, modulus)
    image[0x208:0x308] = signature.to_bytes(256, "little")
    return bytes(image)


def hp_ec_image(length=65536, load=0x10080000, label=b"NPCE123x"):
    """Signed EC format with generated content and no OEM firmware bytes."""
    image = bytearray(0x330 + length)
    image[:8] = bytes.fromhex("6187781644440101")
    # Key-signature field is retained but vendor trust is not part of extraction.
    image[0x108:0x208] = bytes(range(256))
    struct.pack_into("<4I", image, 0x308, 0, load, load, length)
    image[0x330:] = bytes(i % 251 for i in range(length))
    if label:
        image[0x430:0x430 + len(label) + 2] = b"\0" + label + b"\0"
    return sign_hp_ec(image)


def fdm_image(records, size=0x100000, map_offset=0xE0000, revision=1):
    """Generate an HFDM image from (offset, payload, region-id) EC records."""
    data = bytearray(b"\xff" * size)
    ec_guid = uuid.UUID("a73ef3bf-33cc-43a9-b39c-a912c7489a57").bytes_le
    map_guid = uuid.UUID("f078c1a0-fc52-4c3f-be1f-d688815a62c0").bytes_le
    entries = bytearray()
    for offset, payload, region_id in records:
        data[offset:offset + len(payload)] = payload
        entries += struct.pack("<16s16sQQI32s", ec_guid, region_id.to_bytes(16, "little"),
                               offset, len(payload), 1, hashlib.sha256(payload).digest())
    entries += struct.pack("<16s16sQQI32s", map_guid, bytes(16), map_offset, 4096, 1, bytes(32))
    header = bytearray(struct.pack("<4sIIIBBBBQ", b"HFDM", 28 + len(entries), 28, 84,
                                   0, revision, 0, 0, 0x100000000 - size))
    header[19] = -sum(header) & 255
    data[map_offset:map_offset + len(header) + len(entries)] = header + entries
    return bytes(data)


def ite_image(size=128 * 1024, signature=0x40, crc=True, mirror_kib=None, reset_target=0x100):
    """Generated ITE 8051 image; reference bitwise CRC, no vendor bytes/names."""
    data = bytearray((i % 251 for i in range(size)))
    data[:3] = b"\x02" + reset_target.to_bytes(2, "big")
    for address in (3, 11, 19, 27, 35):
        data[address:address + 3] = b"\x02\x02\x00"
    data[signature:signature + 16] = bytes.fromhex(
        "A5 A5 A5 A5 A5 A5 A6 10 85 12 5A 5A AA 7F 55 55")
    if mirror_kib is not None:
        data[signature + 13] = mirror_kib - 1
    if crc:
        value = 0xFFFF
        for byte in data[:signature] + data[signature + 16:]:
            value ^= byte << 8
            for _ in range(8):
                value = ((value << 1) ^ (0x8005 if value & 0x8000 else 0)) & 0xFFFF
        data[signature + 10:signature + 12] = value.to_bytes(2, "big")
    else:
        data[signature + 7] |= 4
    return bytes(data)


def ccg_image(capacity=128 * 1024, row_size=256, modern=False):
    import binascii
    data = bytearray(b"\xff" * capacity)
    start, size = 0x2000, 0x5000
    body = bytearray((i % 251 for i in range(size)))
    struct.pack_into("<II", body, 0, 0x20004000, start + 0x101)
    data[start:start + size] = body
    if modern:
        base = capacity - 128
        data[base:base + 128] = bytes(128)
        struct.pack_into("<II", data, base, start, size)
        data[base + 86:base + 88] = b"FI"
        struct.pack_into("<I", data, base + 88, binascii.crc32(body) & 0xFFFFFFFF)
    else:
        base = capacity - 64
        data[base:base + 64] = bytes(64)
        data[base] = (-sum(body)) & 255
        struct.pack_into("<H", data, base + 5, start // row_size - 1)
        struct.pack_into("<I", data, base + 9, size)
        data[base + 22:base + 24] = b"YC"
    return bytes(data)


def ccg_flash():
    data = bytearray(ccg_image())
    struct.pack_into("<II", data, 0, 0x20002000, 0x81)
    data[0x80:0x84] = bytes.fromhex("00b500bd")
    return bytes(data)


def ccg_update_payload(capacity=128 * 1024, row=256, modern=False):
    full = bytearray(ccg_image(capacity, row, modern))
    full[-2 * row:-row] = full[-row:]
    return bytes(full[0x2000:-row])


def iflash_image(tag, payload, padding=0):
    return b"$_IFLASH" + tag.encode("ascii").ljust(8, b"_") + struct.pack(
        "<II", len(payload) + padding, len(payload)) + payload + b"\xff" * padding


def named_pfs(entries, revision=1):
    def record(guid, body):
        header = bytearray(72 if revision == 1 else 88)
        header[:16] = guid
        struct.pack_into("<I", header, 16, revision)
        struct.pack_into("<I", header, 40, len(body))
        return bytes(header) + body
    contents, names = b"", b""
    for i, (name, payload) in enumerate(entries):
        guid = uuid.UUID(int=i + 1).bytes_le
        contents += record(guid, payload)
        names += struct.pack("<I", 1) + guid + bytes(12) + struct.pack("<H", len(name))
        names += name.encode("utf-16-le") + b"\0\0"
    info_guid = int("E0717CE3A9BB25824B9F0DC8FD041960", 16).to_bytes(16, "little")
    contents += record(info_guid, names)
    return pfs_volume(contents)


def pfs_volume(contents):
    return struct.pack('<8sII', b'PFS.HDR.', 1, len(contents)) + contents + struct.pack(
        '<II8s', len(contents), zlib.crc32(contents) ^ 0xFFFFFFFF, b'PFS.FTR.')
