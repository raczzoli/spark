# SPDX-License-Identifier: GPL-2.0-or-later
"""Semantic extraction across container/controller formats, without board filenames."""
import json
from pathlib import Path
import struct
import tempfile
import unittest
import uuid
import zipfile

from app.bios import export_zip, read_span
from app.bios_parser import analyze
from tests.bios_fixtures import (ccg_image, firmware_file, iflash_image, intel_image,
                                microchip_image, named_pfs, section, volume)


class RegionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()

    def parse(self, data, name="anonymous.bin"):
        path = self.root / name
        path.write_bytes(data)
        tree = analyze(path, self.cache)
        regions = [tree.nodes[i] for i in tree.regions]
        self.assertEqual(path.read_bytes(), data)
        for node in regions:
            if node.span.source_offset is not None:
                self.assertEqual(read_span(self.cache, node.span),
                                 data[node.span.source_offset:node.span.source_offset + node.span.size])
        return tree, regions

    def test_only_large_descriptor_regions_are_presented(self):
        tree, regions = self.parse(intel_image())
        self.assertEqual([r.name for r in regions], ["BIOS", "EC", "Intel ME / CSME", "Flash descriptor"])
        self.assertTrue(any(n.kind == "UEFI volume" for n in tree.nodes))
        self.assertFalse(any(n.kind == "UEFI volume" for n in regions))

    def test_microchip_detected_at_arbitrary_offsets_and_renaming_changes_nothing(self):
        image = microchip_image()
        data = bytes(2345) + image + bytes(57)
        first, regions = self.parse(data)
        self.assertEqual([n.name for n in regions], ["EC"])
        self.assertEqual(regions[0].span.source_offset, 2345)
        self.assertEqual(read_span(self.cache, regions[0].span), image)
        _, renamed = self.parse(data, "NOT_A_SPECIFIC_BOARD.rom")
        self.assertEqual([(n.name, n.kind, n.span) for n in regions], [(n.name, n.kind, n.span) for n in renamed])

    def test_ccg_cy_and_crc_images_are_pd_with_validated_ranges_and_vectors(self):
        for capacity in (64 * 1024, 128 * 1024):
            for row_size in (128, 256):
                for modern in (False, True):
                    with self.subTest(capacity=capacity, row=row_size, modern=modern):
                        image = ccg_image(capacity, row_size, modern)
                        _, regions = self.parse(b"PREFIX" * 19 + image + b"TAIL")
                        pd = [n for n in regions if n.name == "USB-PD"]
                        self.assertEqual(len(pd), 1)
                        self.assertEqual(read_span(self.cache, pd[0].span), image)

    def test_corrupt_checksums_and_signature_strings_are_not_pd_firmware(self):
        for modern in (False, True):
            image = bytearray(ccg_image(modern=modern))
            image[0x2300] ^= 0x55
            _, regions = self.parse(bytes(image))
            self.assertFalse(any(n.name.startswith("USB-PD") for n in regions))
        _, regions = self.parse((b"EC PD TPS65987 PHCM\x01 YC FI" * 5000))
        self.assertEqual(regions[0].name, "Unidentified image")

    def test_driver_names_do_not_become_ec_or_pd_downloads(self):
        files = [firmware_file([section(b"MZ" + bytes(4094), 0x10)], name=name)
                 for name in ("ECFirmwareUpdateDxe", "UsbPdFirmwareDriver", "CcgUpdate")]
        _, regions = self.parse(volume(files, size=32768))
        self.assertEqual([n.name for n in regions], ["BIOS"])

    def test_incomplete_controller_headers_do_not_produce_cut_off_downloads(self):
        for data in (microchip_image()[:-1], ccg_image()[:-1]):
            _, regions = self.parse(data)
            self.assertEqual(regions[0].name, "Unidentified image")

    def test_controller_capsule_is_not_mislabeled_as_bios(self):
        ec = microchip_image()
        header = uuid.UUID("539182b9-abb5-4391-b69a-e3a943f72fcc").bytes_le
        header += struct.pack("<III", 28, 0, 28 + len(ec))
        _, regions = self.parse(header + ec)
        self.assertEqual([n.name for n in regions], ["EC"])
        self.assertEqual(read_span(self.cache, regions[0].span), ec)

    def test_wrapped_spi_image_keeps_bios_and_ec_region_boundaries(self):
        spi = intel_image()
        _, regions = self.parse(iflash_image("BIOSIMG", spi))
        self.assertEqual([n.name for n in regions],
                         ["SPI flash", "BIOS", "EC", "Intel ME / CSME", "Flash descriptor"])
        self.assertEqual(read_span(self.cache, regions[0].span), spi)
        bios = next(n for n in regions if n.name == "BIOS")
        self.assertEqual(read_span(self.cache, bios.span), spi[8192:5 * 4096])

    def test_platform_data_is_not_usb_pd_and_truncation_is_visible(self):
        data = bytearray(intel_image())
        struct.pack_into("<I", data, 0x40 + 4 * 4, 7 | (7 << 16))
        _, regions = self.parse(bytes(data[:-500]))
        self.assertFalse(any(n.name == "USB-PD" for n in regions))
        region = next(n for n in regions if n.name == "Platform data")
        self.assertIn("incomplete", region.kind)
        self.assertEqual(region.span.size, 4096 - 500)

    def test_in_image_and_compressed_payloads_are_promoted_to_regions(self):
        from uefi_firmware import efi_compressor
        ec, pd = microchip_image(), ccg_image()
        sections = section(ec)
        sections += b"\x00" * (-len(sections) % 4) + section(pd)
        compressed = efi_compressor.EfiCompress(sections, len(sections))
        body = struct.pack("<IB", len(sections), 1) + compressed
        tree, regions = self.parse(volume([firmware_file([section(body, 1)])], size=65536))
        self.assertEqual([n.name for n in regions], ["BIOS", "EC", "USB-PD"])
        for node, expected in zip(regions[1:], (ec, pd)):
            self.assertEqual(read_span(self.cache, node.span), expected)
            self.assertIsNone(node.span.source_offset)

    def test_iflash_records_use_declared_roles_and_exclude_padding(self):
        payload = bytes(range(256)) * 512
        data = iflash_image("EC_IMG", payload, padding=4096)
        data += iflash_image("BIOSIMG", volume([firmware_file([section(b"test")])]))
        _, regions = self.parse(data)
        self.assertEqual([n.name for n in regions], ["BIOS", "EC"])
        ec = next(n for n in regions if n.name == "EC")
        self.assertEqual(read_span(self.cache, ec.span), payload)
        self.assertIn("EC_IMG", ec.note)

    def test_pfs_r1_r2_metadata_maps_payload_guids_without_using_input_name(self):
        for revision in (1, 2):
            ec, pd = bytes(range(256)) * 128, bytes(range(255)) * 256
            data = named_pfs([("Embedded Controller Firmware", ec), ("USB PD Firmware", pd),
                              ("EC Updater", b"MZ" + bytes(8192))], revision)
            _, regions = self.parse(data)
            self.assertEqual([n.name for n in regions], ["EC", "USB-PD"])
            self.assertEqual([read_span(self.cache, n.span) for n in regions], [ec, pd])

    def test_global_zip_contains_only_the_region_downloads(self):
        data = microchip_image() + ccg_image()
        tree, regions = self.parse(data)
        output = self.root / "regions.zip"
        export_zip(self.cache, tree, 0, output)
        with zipfile.ZipFile(output) as archive:
            manifest = json.loads(archive.read("tree.json"))
            self.assertEqual([n["name"] for n in manifest["nodes"]], ["EC", "USB-PD"])
            self.assertEqual(len(archive.namelist()), 3)
            for record, region in zip(manifest["nodes"], regions):
                self.assertEqual(archive.read(record["files"]["node"]["path"]), read_span(self.cache, region.span))

    def test_unknown_does_not_claim_ec_pd_are_absent(self):
        tree, regions = self.parse(bytes(range(256)) * 100)
        self.assertEqual(regions[0].name, "Unidentified image")
        self.assertIn("unsupported format", " ".join(tree.warnings))


if __name__ == "__main__":
    unittest.main()
