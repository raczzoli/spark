# SPDX-License-Identifier: GPL-2.0-or-later
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

from app.bios import Span, export_bin, export_zip, read_span
from app.bios_parser import analyze
from app.bios_regions import ite_crc16, ite_images
from tests.bios_fixtures import firmware_file, ite_image, section, volume


class IteRegionTests(unittest.TestCase):
    def detect(self, data, bounded=False):
        return list(ite_images(data, Span(0, len(data), 0), bounded=bounded))

    def test_crc_reference_vector(self):
        self.assertEqual(ite_crc16(b"123456789"), 0xAEE7)

    def test_crc_establishes_multiple_image_sizes_and_moved_signature_offsets(self):
        for size, signature in ((65536, 0x40), (131072, 0x80), (196608, 0xF0), (262144, 0x60)):
            with self.subTest(size=size, signature=signature):
                image = ite_image(size, signature)
                prefix = b"unrelated prefix" * 17
                regions = self.detect(prefix + image + b"\xff" * 32768)
                self.assertEqual(len(regions), 1)
                self.assertEqual(regions[0].role, "EC")
                self.assertEqual(regions[0].span, Span(len(prefix), size, len(prefix)))
                self.assertIn("CRC-16", regions[0].evidence)

    def test_image_beyond_first_bios_padding_is_found(self):
        image = ite_image()
        data = bytes(70001) + image + bytes(40000)
        regions = self.detect(data)
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0].span.source_offset, 70001)

    def test_header_length_supports_non_capacity_sizes_without_rounding(self):
        for kib, signature in ((96, 0x40), (127, 0x80), (160, 0xF0), (255, 0x60)):
            with self.subTest(kib=kib, signature=signature):
                image = ite_image(kib * 1024, signature, mirror_kib=kib)
                prefix = bytes(12345)
                data = prefix + image + b"\xff" * 8192
                regions = self.detect(data)
                self.assertEqual(len(regions), 1)
                self.assertEqual(regions[0].span, Span(len(prefix), len(image), len(prefix)))
                self.assertIn("CRC-covered firmware extent", regions[0].evidence)
                # The candidate from the header needs its matching checksum.
                broken = bytearray(data)
                broken[len(prefix) + 600] ^= 0x80
                self.assertEqual(self.detect(bytes(broken)), [])
                self.assertEqual(self.detect(prefix + image[:-1]), [])

    def test_declared_length_alone_and_vectors_outside_it_are_rejected(self):
        image = bytearray(ite_image(127 * 1024, mirror_kib=127))
        image[0x4D] -= 1
        self.assertEqual(self.detect(bytes(image) + bytes(8192)), [])
        image = ite_image(1024, mirror_kib=1, reset_target=0x1000)
        self.assertEqual(self.detect(image + bytes(8192)), [])

    def test_complete_payload_preserves_data_outside_the_crc_extent(self):
        image = ite_image(127 * 1024, mirror_kib=127)
        payload = image + bytes(range(256)) * 4
        regions = self.detect(payload, bounded=True)
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0].span.size, len(payload))
        self.assertIn("130,048 bytes", regions[0].evidence)
        self.assertIn("complete enclosing payload is 131,072 bytes", regions[0].evidence)
        self.assertEqual(self.detect(payload)[0].span.size, len(image))

    def test_corruption_and_truncation_are_not_valid_downloads(self):
        valid = ite_image()
        broken = bytearray(valid)
        broken[10000] ^= 0x10
        for image in (valid[:-1], bytes(broken)):
            self.assertEqual(self.detect(image), [])

    def test_complete_signature_and_vectors_are_required(self):
        valid = ite_image()
        for offset in (0, 0x40, 0x48, 0x4C, 0x4E):
            image = bytearray(valid)
            image[offset] ^= 0x10
            with self.subTest(offset=offset):
                self.assertEqual(self.detect(bytes(image)), [])
        self.assertEqual(self.detect((b"ITE EC-V14.6\0" + b"\xa5" * 6) * 10000), [])

    def test_disabled_crc_requires_exact_input_or_payload_extent(self):
        for kib in (127, 128):
            with self.subTest(kib=kib):
                image = ite_image(kib * 1024, crc=False, mirror_kib=kib)
                regions = self.detect(image, bounded=True)
                self.assertEqual(len(regions), 1)
                self.assertIn("CRC checking is disabled", regions[0].evidence)
                self.assertEqual(self.detect(image), [])
                self.assertEqual(self.detect(bytes(8192) + image + bytes(8192)), [])
                self.assertEqual(self.detect(image[:-1], bounded=True), [])

    def test_crc_disabled_raw_ffs_file_has_explicit_bounds(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cache = root / "cache"
            cache.mkdir()
            image = ite_image(127 * 1024, crc=False, mirror_kib=127)
            header = bytearray(firmware_file([])[:24])
            header[18] = 1  # EFI_FV_FILETYPE_RAW
            header[20:23] = (len(image) + 24).to_bytes(3, "little")
            source = root / "unnamed.fd"
            source.write_bytes(volume([bytes(header) + image], 262144))
            tree = analyze(source, cache)
            ec = next(tree.nodes[i] for i in tree.regions if tree.nodes[i].name == "EC")
            self.assertEqual(read_span(cache, ec.span), image)

    def test_compressed_raw_payload_is_found_and_exports_exactly(self):
        from uefi_firmware import efi_compressor
        for crc in (True, False):
            with self.subTest(crc=crc), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                cache = root / "cache"
                cache.mkdir()
                image = ite_image(127 * 1024, crc=crc, mirror_kib=127)
                if crc:
                    # Preserve a container's nonempty trailing storage even
                    # when the CRC describes only the firmware mirror.
                    image += bytes(range(256)) * 4
                payload = section(image)
                compressed = efi_compressor.EfiCompress(payload, len(payload))
                data = volume([firmware_file([section(struct.pack("<IB", len(payload), 1) + compressed, 1)])], 65536)
                source = root / "any-name.fd"
                source.write_bytes(data)
                tree = analyze(source, cache)
                regions = [tree.nodes[i] for i in tree.regions]
                self.assertEqual([n.name for n in regions], ["BIOS", "EC"])
                ec = regions[1]
                self.assertIsNone(ec.span.source_offset)
                self.assertEqual(read_span(cache, ec.span), image)
                export_bin(cache, tree, ec.id, root / "ec.bin")
                self.assertEqual((root / "ec.bin").read_bytes(), image)
                export_zip(cache, tree, 0, root / "all.zip")
                with zipfile.ZipFile(root / "all.zip") as archive:
                    self.assertEqual(archive.read("EC/EC.bin"), image)
                    self.assertEqual(len(json.loads(archive.read("tree.json"))["nodes"]), 2)
                self.assertEqual(source.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
