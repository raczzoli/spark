# SPDX-License-Identifier: GPL-2.0-or-later
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile
import zlib

from app.bios import Span, export_bin, export_zip, read_span
from app.bios_ami import raw_areas
from app.bios_containers import (ami_components, dell_biosguard_image, dell_streams,
                                 pfs_entries, valid_pfs)
from app.bios_parser import analyze
from app.bios_regions import ene_images, hp_ec_images, pfs_records
from tests.bios_fixtures import hp_ec_image, ite_image, named_pfs, nds32_image, pfs_volume
from tests.bios_container_fixtures import (ami_layout_image, ami_package, dell_bg_volume,
                                          dell_envelope, hp_pss_image, sign_hp_pss)


class ContainerTests(unittest.TestCase):
    def test_compressed_pfs_versions_relocate_and_preserve_every_byte(self):
        for revision in (1, 2):
            pfs = named_pfs([('Embedded Controller', bytes(range(256)) * 16)], revision)
            data = bytes(219) + dell_envelope(pfs) + b'other data'
            self.assertEqual(list(dell_streams(data)), [(219, pfs)])
            self.assertTrue(valid_pfs(pfs))

    def test_envelope_corruption_truncation_utilities_and_bombs_rejected(self):
        pfs = named_pfs([('Embedded Controller', bytes(8192))])
        data = dell_envelope(pfs)
        for offset in (0, 4, 5, 15, 19, len(data) - 16, len(data) - 5, len(data) - 1):
            broken = bytearray(data)
            broken[offset] ^= 1
            self.assertEqual(list(dell_streams(bytes(broken))), [], offset)
        for truncated in (data[:-1], data[:16]):
            self.assertEqual(list(dell_streams(truncated)), [])
        self.assertEqual(list(dell_streams(dell_envelope(pfs, 0xBB))), [])
        self.assertEqual(list(dell_streams(data, limit=1024)), [])
        bad = bytearray(pfs)
        bad[-12] ^= 1
        self.assertEqual(list(dell_streams(dell_envelope(bad))), [])

    def test_decompression_budget_applies_across_multiple_streams(self):
        pfs = named_pfs([('EC', bytes(8192))])
        data = dell_envelope(pfs) * 2
        self.assertEqual(len(list(dell_streams(data, limit=len(pfs)))), 1)

    def test_malformed_pfs_entry_invalidates_volume_semantics(self):
        pfs = bytearray(named_pfs([('Embedded Controller', bytes(8192))]))
        struct.pack_into('<I', pfs, 16 + 16, 99)
        pfs = pfs_volume(pfs[16:-16])
        self.assertEqual(pfs_entries(pfs), [])
        self.assertEqual(list(pfs_records(pfs, Span(0, len(pfs), 0))), [])

    def test_ami_directory_bounds_single_and_multiple_blocks(self):
        ec = nds32_image(96 * 1024)
        data = ami_package([('arbitrary.bin', '/EC', [ec]), ('BIOS_FV_MAIN', '/P', [b'A' * 4096, b'B' * 8192])])
        entries = list(ami_components(bytes(413) + data + b'tail'))
        self.assertEqual([x.data for x in entries], [ec, b'A' * 4096 + b'B' * 8192])
        self.assertEqual(entries[0].package_start, 413)
        self.assertEqual(entries[0].package_end, 413 + len(data))
        self.assertIsNotNone(entries[0].offset)
        self.assertIsNone(entries[1].offset)

    def test_ami_bad_signature_script_key_and_directory_reject_all_components(self):
        data = ami_package([('ec', '/EC', [bytes(4096)]), ('bios', '/P', [bytes(4096)])])
        first = struct.unpack_from('<I', data)[0]
        for offset in (0, 8, 17, first, first + 48, first + 100, len(data) - 1):
            broken = bytearray(data)
            broken[offset] ^= 1
            self.assertEqual(list(ami_components(bytes(broken))), [], offset)
        self.assertEqual(list(ami_components(data[:-1])), [])
        self.assertEqual(list(ami_components(data.replace(b'1 /EC 1', b'1 /EC 9'))), [])

    def test_biosguard_metadata_orders_blocks_without_padding_guess(self):
        for revision in (1, 2):
            data = dell_bg_volume([(4096, b'B' * 8192, False, None), (0, b'A' * 4096, True, None)], revision)
            image, evidence = dell_biosguard_image(data)
            self.assertEqual(image, b'A' * 4096 + b'B' * 8192)
            self.assertIn('1 of 2 blocks', evidence)

    def test_biosguard_rejects_gaps_overlaps_mismatched_metadata_or_bad_signature(self):
        for offset, metadata in ((8192, None), (2048, None), (4096, 8000)):
            data = dell_bg_volume([(0, bytes(4096), True, None), (offset, bytes(8192), True, metadata)])
            self.assertIsNone(dell_biosguard_image(data))
        data = bytearray(dell_bg_volume([(0, bytes(4096), True, None)]))
        data[200] ^= 1
        self.assertIsNone(dell_biosguard_image(pfs_volume(data[16:-16])))

    def test_ami_map_supplies_extents_at_different_locations_and_sizes(self):
        for size in (96 * 1024, 192 * 1024, 256 * 1024):
            for prefix in (0, 137):
                data = bytes(prefix) + ami_layout_image(nds32_image(size))
                areas = list(raw_areas(data))
                self.assertEqual([(o, n) for o, n, _ in areas], [(prefix + 0x3000, size)])

    def test_ami_map_needs_valid_ffs_and_two_volume_anchors(self):
        data = ami_layout_image(nds32_image())
        for offset in (72 + 16, 72 + 20, 72 + 24 + 3, 50, len(data) - 4096 + 50):
            broken = bytearray(data)
            broken[offset] ^= 1
            self.assertEqual(list(raw_areas(bytes(broken))), [], offset)
        self.assertEqual(list(raw_areas(data[:-1])), [])

    def test_reserved_rom_area_does_not_expand_a_crc_delimited_ec(self):
        # A map can reserve much more space than the controller image. Neither
        # empty padding nor unrelated trailing bytes become EC merely by being
        # in that area. Explicit EC package payload preservation is tested in
        # test_bios_ite separately.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for number, (kib, padding) in enumerate(((96, b'\xff'), (127, b'\x53'))):
                image = ite_image(kib * 1024, mirror_kib=kib)
                data = bytes(137) + ami_layout_image(image + padding * (64 * 1024))
                source, cache = root / 'unrelated.bin', root / str(number)
                source.write_bytes(data)
                cache.mkdir()
                tree = analyze(source, cache)
                ec = [tree.nodes[i] for i in tree.regions if tree.nodes[i].name.startswith('EC')]
                self.assertEqual(len(ec), 1)
                self.assertEqual(ec[0].span.source_offset, 137 + 0x3000)
                self.assertEqual(read_span(cache, ec[0].span), image)
                export_bin(cache, tree, ec[0].id, root / 'ec.bin')
                self.assertEqual((root / 'ec.bin').read_bytes(), image)
                export_zip(cache, tree, 0, root / 'all.zip')
                with zipfile.ZipFile(root / 'all.zip') as archive:
                    self.assertEqual(archive.read('EC/EC.bin'), image)

    def test_f1_hp_selector_retains_rsa_verification(self):
        data = bytearray(hp_ec_image())
        data[6] = 0xF1
        self.assertEqual(len(list(hp_ec_images(data, Span(0, len(data), 0)))), 1)
        data[-1] ^= 1
        self.assertEqual(list(hp_ec_images(data, Span(0, len(data), 0))), [])

    def test_hp_pss_lengths_loads_offsets_and_signed_extension(self):
        for length, load, prefix in ((8192, 0x10058000, 51), (505856, 0x10060000, 7301)):
            image = hp_pss_image(length, load)
            data = bytes(prefix) + image + bytes(999)
            found = list(hp_ec_images(data, Span(500, len(data), None, 'Decoded')))
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].span, Span(500 + prefix, len(image), None, 'Decoded'))
            self.assertIn('RSA-3072/PSS', found[0].evidence)

    def test_hp_pss_rejects_corruption_invalid_addresses_and_truncation(self):
        data = hp_pss_image()
        for offset in (4, 12, 780, 0x48C, 0x498, 0x4AF, 0x4D0, len(data) - 1):
            broken = bytearray(data)
            broken[offset] ^= 1
            self.assertEqual(list(hp_ec_images(broken, Span(0, len(broken), 0))), [], offset)
        for offset, value in ((0x490, 0), (0x494, 0), (0x498, 0xFFFFFFFF)):
            broken = bytearray(data)
            struct.pack_into('<I', broken, offset, value)
            broken = sign_hp_pss(broken)
            self.assertEqual(list(hp_ec_images(broken, Span(0, len(broken), 0))), [])
        self.assertEqual(list(hp_ec_images(data[:-1], Span(0, len(data) - 1, 0))), [])

    def test_ene_boot_profile_needs_explicit_extent_and_valid_banked_entry(self):
        data = bytearray(b'\x90' * (96 * 1024))
        data[:16] = b'\x80\x0e\x13\0' + bytes.fromhex('20250123') + b'ENE Haru'
        data[0x1000:0x1003] = b'\x02\x18\x40'
        span = Span(73, len(data), 73)
        self.assertEqual(list(ene_images(data, span)), [])
        found = list(ene_images(data, span, bounded=True))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].span, span)
        for offset, value in ((0, 2), (1, 10), (6, 0xFA), (7, 0x32), (8, 0), (0x1000, 0), (0x1001, 0)):
            broken = data.copy()
            broken[offset] = value
            self.assertEqual(list(ene_images(broken, span, bounded=True)), [])

    def test_hp_pss_checks_entire_encoding_not_just_trailing_digest(self):
        from tests.bios_container_fixtures import hp_pss_key
        data = hp_pss_image()
        modulus, _ = hp_pss_key()
        encoded = bytearray(pow(int.from_bytes(data[780:1164], 'little'), 65537, modulus).to_bytes(384, 'big'))
        for offset in (0, 180, 285, 286, 330, 383):
            broken = encoded.copy()
            broken[offset] ^= 0x80 if offset == 0 else 1
            image = sign_hp_pss(bytearray(data), broken)
            self.assertEqual(list(hp_ec_images(image, Span(0, len(image), 0))), [])

    def test_new_formats_have_exact_bin_and_zip_exports(self):
        ec = nds32_image(128 * 1024)
        samples = [(dell_envelope(named_pfs([('EC', ec)], 2)), ec),
                   (ami_package([('arbitrary', '/EC', [ec])]), ec),
                   (ami_layout_image(ec), ec), (hp_pss_image(), hp_pss_image())]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for i, (data, expected) in enumerate(samples):
                cache = root / str(i)
                cache.mkdir()
                source = root / f'unrelated-{i}.bin'
                source.write_bytes(data)
                tree = analyze(source, cache)
                node = next(tree.nodes[i] for i in tree.regions if tree.nodes[i].name == 'EC')
                export_bin(cache, tree, node.id, root / 'ec.bin')
                self.assertEqual((root / 'ec.bin').read_bytes(), expected)
                export_zip(cache, tree, 0, root / 'all.zip')
                with zipfile.ZipFile(root / 'all.zip') as archive:
                    self.assertEqual(archive.read('EC/EC.bin'), expected)
                self.assertEqual(source.read_bytes(), data)


if __name__ == '__main__':
    unittest.main()
