# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent format evidence and exact multi-EC exports, without OEM blobs."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

from app.bios import Span, export_bin, export_zip, read_span
from app.bios_fdm import ec_regions
from app.bios_parser import analyze
from app.bios_regions import ite_images, microchip_images
from tests.bios_fixtures import (fdm_image, firmware_file, microchip_v0_image,
                                nds32_image, section, volume)


def microchip_regions(data):
    return list(microchip_images(data, Span(0, len(data), 0)))


class PhcmV0Tests(unittest.TestCase):
    def test_sizes_sram_layouts_and_relocated_headers(self):
        for length, load, payload in ((0x9000, 0xD0000, 128), (0x12340, 0xB0000, 256),
                                      (0x10000, 0xE0000, 192)):
            image = bytes(microchip_v0_image(length, load, payload))
            data = bytes(357) + image + bytes(79)
            with self.subTest(length=length, load=load):
                regions = microchip_regions(data)
                self.assertEqual(len(regions), 1)
                self.assertEqual(regions[0].span, Span(357, len(image), 357))
                self.assertIn("SHA-256", regions[0].evidence)

    def test_corruption_and_truncation_do_not_produce_ec_download(self):
        image = microchip_v0_image()
        for position in (5, 64, 100, 128 + 0x801, len(image) - 64, len(image) - 1):
            bad = bytearray(image)
            bad[position] ^= 1
            with self.subTest(corrupt=position):
                self.assertEqual(microchip_regions(bad), [])
        for missing in (1, 32, 64, len(image) - 127):
            with self.subTest(truncated=missing):
                self.assertEqual(microchip_regions(image[:-missing]), [])
        self.assertEqual(microchip_regions(b"PHCM_1701" * 1024), [])

    def test_valid_header_digest_does_not_override_invalid_address_or_bounds(self):
        for offset, fmt, value in ((12, "<I", 0xD0000), (12, "<I", 0x20000001),
                                    (8, "<I", 0xFFFFFF00), (20, "<I", 0x81),
                                    (20, "<I", 0xFFFFFFC0), (16, "<H", 0)):
            bad = bytearray(microchip_v0_image())
            struct.pack_into(fmt, bad, offset, value)
            bad[64:96] = hashlib.sha256(bad[:64]).digest()
            with self.subTest(offset=offset, value=value):
                self.assertEqual(microchip_regions(bad), [])


class FlashMapTests(unittest.TestCase):
    def setUp(self):
        self.first = bytes(range(251)) * 20
        self.second = nds32_image()
        self.records = [(0x8000, self.first, 7), (0x40000, self.second, 8)]

    def test_declared_roles_work_without_controller_signature_or_filename(self):
        for revision in (0, 1, 2, 3, 4):
            data = fdm_image(self.records, revision=revision)
            regions = list(ec_regions(data))
            self.assertEqual([(r.offset, r.size) for r in regions],
                             [(0x8000, len(self.first)), (0x40000, len(self.second))])
            self.assertTrue(all("SHA-256" in r.evidence for r in regions))

    def test_wrapper_and_cropped_image_use_flash_map_coordinates(self):
        data = fdm_image(self.records)
        for prefix, crop in ((2345, 0), (0, 4096), (83, 4096)):
            modified = b"x" * prefix + data[crop:] + b"tail"
            regions = list(ec_regions(modified))
            self.assertEqual([r.offset for r in regions],
                             [offset + prefix - crop for offset, _, _ in self.records])
            self.assertEqual([modified[r.offset:r.offset + r.size] for r in regions],
                             [self.first, self.second])

    def test_adjacent_ec_records_preserve_boot_data_and_distinct_ids(self):
        records = [(0, bytes(512), 1), (512, bytes(3584), 1),
                   (4096, bytes(4096), 2), (12288, bytes(4096), 2)]
        regions = list(ec_regions(fdm_image(records)))
        self.assertEqual([(r.offset, r.size) for r in regions], [(0, 4096), (4096, 4096), (12288, 4096)])
        self.assertIn("2 EC record(s)", regions[0].evidence)

    def test_invalid_headers_and_truncated_table_are_rejected(self):
        data = fdm_image(self.records)
        marker = data.index(b"HFDM")
        for offset, fmt, value in ((16, "B", 1), (17, "B", 5), (12, "<I", 0),
                                    (12, "<I", 83), (8, "<I", 27), (4, "<I", 0xFFFFFFFF)):
            bad = bytearray(data)
            struct.pack_into(fmt, bad, marker + offset, value)
            bad[marker + 19] = 0
            bad[marker + 19] = -sum(bad[marker:marker + 28]) & 255
            with self.subTest(offset=offset, value=value):
                self.assertEqual(list(ec_regions(bad)), [])
        bad = bytearray(data)
        bad[marker + 19] ^= 1
        self.assertEqual(list(ec_regions(bad)), [])
        end = marker + struct.unpack_from("<I", data, marker + 4)[0]
        self.assertEqual(list(ec_regions(data[:end - 1])), [])

    def test_corrupt_payload_or_descriptor_is_not_promoted_by_a_guid_string(self):
        data = fdm_image(self.records)
        entry = data.index(b"HFDM") + 28
        for offset in (0x8000 + 51, entry, entry + 32, entry + 40, entry + 52):
            bad = bytearray(data)
            bad[offset] ^= 1
            regions = list(ec_regions(bad))
            self.assertEqual([(r.offset, r.size) for r in regions], [(0x40000, len(self.second))])
        bad = bytearray(data)
        struct.pack_into("<I", bad, entry + 48, 3)  # disabled record
        self.assertEqual([r.offset for r in ec_regions(bad)], [0x40000])

    def test_unavailable_region_does_not_invent_missing_bytes(self):
        data = fdm_image(self.records)
        cropped = data[0x10000:]
        self.assertEqual([(r.offset, r.size) for r in ec_regions(cropped)],
                         [(0x30000, len(self.second))])

    def test_two_ec_regions_have_lossless_bin_zip_and_no_duplicate_phcm_rows(self):
        first = bytes(512) + bytes(microchip_v0_image())
        data = fdm_image([(0, first[:512], 1), (512, first[512:], 1),
                          (0x40000, self.second, 2)])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("arbitrary.bin", "renamed.rom"):
                source = root / name
                source.write_bytes(data)
                tree = analyze(source, root)
                regions = [tree.nodes[i] for i in tree.regions]
                self.assertEqual([r.name for r in regions], ["EC 1", "EC 2"])
                self.assertIn("Microchip PHCM v0", regions[0].kind)
                self.assertIn("ITE NDS32", regions[1].kind)
                for region, expected in zip(regions, (first, self.second)):
                    output = root / (region.name + ".bin")
                    export_bin(root, tree, region.id, output)
                    self.assertEqual(output.read_bytes(), expected)
                archive_path = root / "all.zip"
                export_zip(root, tree, 0, archive_path)
                with zipfile.ZipFile(archive_path) as archive:
                    manifest = json.loads(archive.read("tree.json"))
                    for record, expected in zip(manifest["nodes"], (first, self.second)):
                        self.assertEqual(archive.read(record["files"]["node"]["path"]), expected)
                self.assertEqual(source.read_bytes(), data)

    def test_compressed_ec_preserves_decoded_offsets(self):
        from uefi_firmware import efi_compressor
        ec = bytes(microchip_v0_image())
        payload = section(ec)
        packed = efi_compressor.EfiCompress(payload, len(payload))
        data = volume([firmware_file([section(struct.pack("<IB", len(payload), 1) + packed, 1)])], 65536)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "compressed.bin"
            source.write_bytes(data)
            tree = analyze(source, root)
            region = next(tree.nodes[i] for i in tree.regions if tree.nodes[i].name == "EC")
            self.assertIsNone(region.span.source_offset)
            self.assertEqual(read_span(root, region.span), ec)


class Nds32Tests(unittest.TestCase):
    def test_only_bounded_images_have_a_known_extent(self):
        image = nds32_image()
        for prefix, bounded, count in ((b"", True, 1), (b"", False, 0), (bytes(4096), True, 0)):
            data = prefix + image
            regions = list(ite_images(data, Span(0, len(data), 0), bounded=bounded))
            self.assertEqual(len(regions), count)
            if regions:
                self.assertEqual(regions[0].span.size, len(image))

    def test_invalid_branch_targets_and_signature_are_rejected(self):
        image = nds32_image()
        for offset, value in ((0, 0x4807FFFF), (0, 0x48FFFFFF), (4, 0), (0x80, 0)):
            bad = bytearray(image)
            struct.pack_into(">I", bad, offset, value)
            self.assertEqual(list(ite_images(bad, Span(0, len(bad), 0), bounded=True)), [])


if __name__ == "__main__":
    unittest.main()
