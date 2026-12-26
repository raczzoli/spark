# SPDX-License-Identifier: GPL-2.0-or-later
import hashlib
from pathlib import Path
import tempfile
import unittest

from app.bios import export_programming_bin, export_rebuilt_bin, read_span
from app.bios_crypto import N, verify_p384
from app.bios_microchip import parse_v3, rebuild_v3, tagged_v3
from app.bios_parser import analyze
from app.bios_programming import inspect_image
from tests.bios_fixtures import microchip_v3_image, tagged_microchip_image


class MicrochipV3Tests(unittest.TestCase):
    def test_p384_rfc6979_sha384_reference_and_invalid_points_scalars(self):
        # RFC 6979 A.2.6, SHA-384, message "sample".
        key = bytes.fromhex(
            'EC3A4E415B4E19A4568618029F427FA5DA9A8BC4AE92E02E06AAE5286B300C64DEF8F0EA9055866064A254515480BC13'
            '8015D9B72D7D57244EA8EF9AC0C621896708A59367F9DFB9F54CA84B3F1C9DB1288B231C3AE0D4FE7344FD2533264720')
        sig = bytes.fromhex(
            '94EDBB92A5ECB8AAD4736E56C691916B3F88140666CE9FA73D64C4EA95AD133C81A648152E44ACF96E36DD1E80FABE46'
            '99EF4AEB15F178CEA1FE40DB2603138F130E740A19624526203B6351D0A3A94FA329C145786E679E7B82C71A38628AC8')
        digest = hashlib.sha384(b'sample').digest()
        self.assertTrue(verify_p384(digest, key, sig))
        self.assertFalse(verify_p384(hashlib.sha384(b'test').digest(), key, sig))
        for bad in (bytes(96), b'\xff' * 96, key[:-1], key[:48] + bytes(48)):
            self.assertFalse(verify_p384(digest, bad, sig))
        for bad in (bytes(96), sig[:48] + N.to_bytes(48, 'big'), sig[:-1]):
            self.assertFalse(verify_p384(digest, key, bad))

    def test_authenticated_and_digest_only_records_include_every_trailer(self):
        for encrypted, signed in ((False, False), (False, True), (True, True)):
            data = microchip_v3_image(encrypted=encrypted, signed=signed)
            layout = parse_v3(data)
            self.assertEqual(layout.end, len(data))
            self.assertEqual(layout.encrypted, encrypted)
            self.assertFalse(inspect_image(data, 'EC').available)
            base = tagged_microchip_image(data, size=512 * 1024, offset=0x1700)
            self.assertTrue(inspect_image(base, 'EC').available)

    def test_bad_header_code_info_signature_and_truncated_record_are_rejected(self):
        data = microchip_v3_image()
        for offset in (8, 176, 224, 400, 320 + 65536, len(data) - 48):
            bad = bytearray(data)
            bad[offset] ^= 0x80
            with self.assertRaises(ValueError):
                parse_v3(bad)
        with self.assertRaises(ValueError):
            parse_v3(data[:-1])

    def test_rebuild_uses_boot_tags_and_preserves_every_other_byte(self):
        old, new = microchip_v3_image(), microchip_v3_image(seed=11)
        for offset in (0x300, 0x2700):
            base = tagged_microchip_image(old, size=512 * 1024, offset=offset)
            result = rebuild_v3(new + b'\xff' * 89, base)
            self.assertEqual(result[:offset], base[:offset])
            self.assertEqual(result[offset:offset + len(new)], new)
            self.assertEqual(result[offset + len(new):], base[offset + len(new):])
            self.assertEqual(len(result), len(base))
            self.assertTrue(tagged_v3(result))
        footer = bytes.fromhex('000000012143658701230000ffffffff')
        self.assertEqual(rebuild_v3(new + footer, base), rebuild_v3(new, base))

    def test_ambiguous_tags_different_geometry_and_additional_records_rejected(self):
        from app.mec_image import crc8
        data = microchip_v3_image()
        base = tagged_microchip_image(data, size=512 * 1024)
        for other in (microchip_v3_image(128 * 1024), microchip_v3_image(encrypted=True), data + b'UNKNOWN'):
            with self.assertRaises(ValueError):
                rebuild_v3(other, base)
        two = bytearray(base)
        offset = 0x20000
        tag = (offset >> 8).to_bytes(3, 'little')
        two[4:8] = tag + bytes([crc8(tag)])
        two[offset:offset + len(data)] = data
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            rebuild_v3(data, two)

    def test_file_worker_api_extracts_authenticated_extent_and_rebuilds(self):
        data = microchip_v3_image()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, base = root / 'random.bin', root / 'base.bin'
            source.write_bytes(bytes(1111) + data + bytes(777))
            tree = analyze(source, root)
            node = next(tree.nodes[i] for i in tree.regions if tree.nodes[i].name == 'EC')
            self.assertEqual(read_span(root, node.span), data)
            base.write_bytes(tagged_microchip_image(data, size=512 * 1024))
            export_rebuilt_bin(root, tree, node.id, base, root / 'result.bin')
            self.assertEqual((root / 'result.bin').read_bytes(), base.read_bytes())
            source.write_bytes(base.read_bytes())
            tree = analyze(source, root)
            node = next(tree.nodes[i] for i in tree.regions if tree.nodes[i].name == 'EC')
            export_programming_bin(root, tree, node.id, root / 'flash.bin')
            self.assertEqual((root / 'flash.bin').read_bytes(), base.read_bytes())
