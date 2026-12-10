import hashlib
import struct
import tempfile
import unittest
import uuid
from pathlib import Path

from app.bios import export_rebuilt_bin
from app.bios_parser import analyze
from app.bios_microchip import parse_v1, tagged_v1, rebuild_v1
from app.bios_ite import rebuild as rebuild_ite
from app.bios_rebuild import can_rebuild
from app.bios_programming import inspect_image
from app.bios_regions import capsule_header, ite_crc16
from tests.bios_fixtures import (microchip_image, tagged_microchip_image,
                                ite_image, nds32_image, volume, firmware_file, section)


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


class RoundThreeTests(unittest.TestCase):
    def test_v1_plain_and_encrypted_rebuild_keep_base_storage(self):
        for encrypted in (False, True):
            old, new = v1_image(encrypted), v1_image(encrypted, 71)
            self.assertEqual(parse_v1(new).end, len(new))
            for offset in (0x300, 0x2700):
                base = tagged_microchip_image(old, size=256 * 1024, offset=offset)
                result = rebuild_v1(new, base)
                self.assertEqual(result, base[:offset] + new + base[offset + len(new):])
                self.assertTrue(inspect_image(result, 'EC').available)
                self.assertTrue(can_rebuild(new, 'EC'))
                footer = bytes.fromhex('0000000121436587') + bytes(4) + b'\xff' * 4
                self.assertEqual(rebuild_v1(new + footer, base), result)

    def test_v1_rejects_bad_digests_signatures_tags_and_truncation(self):
        good = v1_image(True)
        for at in (8, 64, 96, 400, len(good) - 110, len(good) - 70, len(good) - 30):
            data = bytearray(good)
            data[at] ^= 1
            with self.assertRaises(ValueError):
                parse_v1(data)
        with self.assertRaises(ValueError):
            parse_v1(good[:-1])
        base = bytearray(tagged_microchip_image(good, size=256 * 1024))
        base[3] ^= 1
        with self.assertRaises(ValueError):
            tagged_v1(base)

    def test_v1_rejects_ambiguous_and_incompatible_bases(self):
        from app.mec_image import crc8
        old, new = v1_image(), v1_image(seed=91)
        base = bytearray(tagged_microchip_image(old, size=256 * 1024))
        offset = 0x20000
        base[offset:offset + len(old)] = old
        tag = (offset >> 8).to_bytes(3, 'little')
        base[4:8] = tag + bytes([crc8(tag)])
        with self.assertRaises(ValueError):
            rebuild_v1(new, base)
        with self.assertRaises(ValueError):
            rebuild_v1(new, tagged_microchip_image(v1_image(True), size=256 * 1024))

    def test_ite_rebuild_preserves_nonempty_tail_without_rounding(self):
        for old in (ite_image(127 * 1024, mirror_kib=127), nds32_image(127 * 1024, crc_kib=127)):
            new = bytearray(old)
            new[0x1000] ^= 37
            marker = new.find(b'\xa5' * 6)
            new[marker + 10:marker + 12] = ite_crc16(new[:marker] + new[marker + 16:]).to_bytes(2, 'big')
            tail = bytes(range(256)) * 4
            base = old + tail
            result = rebuild_ite(new, base)
            self.assertEqual(result, new + tail)
            self.assertFalse(inspect_image(new, 'EC').available)
            self.assertTrue(can_rebuild(new, 'EC'))
            self.assertFalse(can_rebuild(nds32_image(), 'EC'))
            with self.assertRaises(ValueError):
                rebuild_ite(new, old)
            damaged = bytearray(base)
            damaged[1000] ^= 1
            with self.assertRaises(ValueError):
                rebuild_ite(new, damaged)
            with self.assertRaises(ValueError):
                rebuild_ite(new, ite_image(128 * 1024, mirror_kib=128))

    def test_file_rebuild_does_not_replace_base_or_failed_destination(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for component, base_data in ((v1_image(True), tagged_microchip_image(v1_image(True), size=256 * 1024)),
                    (ite_image(127 * 1024, mirror_kib=127), ite_image(127 * 1024, mirror_kib=127) + bytes(range(256)) * 4)):
                source, base, output = root / 'source.bin', root / 'base.bin', root / 'out.bin'
                cache = root / 'cache'
                cache.mkdir(exist_ok=True)
                source.write_bytes(component)
                base.write_bytes(base_data)
                tree = analyze(source, cache)
                node = next(i for i in tree.regions if tree.nodes[i].name == 'EC')
                export_rebuilt_bin(cache, tree, node, base, output)
                self.assertEqual(output.read_bytes(), base_data)
                with self.assertRaises(ValueError):
                    export_rebuilt_bin(cache, tree, node, base, base)
                base.write_bytes(b'bad base')
                with self.assertRaises(ValueError):
                    export_rebuilt_bin(cache, tree, node, base, output)
                self.assertEqual(output.read_bytes(), base_data)
                self.assertEqual(source.read_bytes(), component)

    def test_oem_capsule_is_not_mislabeled_as_a_complete_bios(self):
        body = volume([firmware_file([section(b'firmware')])])
        for guid in (uuid.uuid4(), uuid.uuid4()):
            data = guid.bytes_le + struct.pack('<III', 32, 0x70001, 32 + len(body)) + bytes(4) + body
            self.assertEqual(capsule_header(data), (32, 0x70001))
            for flags in (0x20000, 0x40000, 0x60000):
                corrupt = bytearray(data)
                struct.pack_into('<I', corrupt, 20, flags)
                self.assertIsNone(capsule_header(corrupt))
            for flags in (0, 0x10000, 0x30000, 0x50000, 0x70000):
                valid = bytearray(data)
                struct.pack_into('<I', valid, 20, flags)
                self.assertEqual(capsule_header(valid), (32, flags))
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                source = root / 'random-name.bin'
                source.write_bytes(data)
                tree = analyze(source, root)
                self.assertEqual([tree.nodes[i].name for i in tree.regions], ['BIOS update package'])
            for at in (19, 23, 24):
                corrupt = bytearray(data)
                corrupt[at] ^= 128
                self.assertIsNone(capsule_header(corrupt))


if __name__ == '__main__':
    unittest.main()
