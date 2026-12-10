# SPDX-License-Identifier: GPL-2.0-or-later
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

from app.bios import Span, export_bin, export_zip, read_span
from app.bios_parser import analyze
from app.bios_regions import hp_ec_images
from tests.bios_fixtures import (firmware_file, hp_ec_image, hp_ec_key,
                                section, sign_hp_ec, volume)


class HpEcRegionTests(unittest.TestCase):
    def detect(self, data, span=None):
        return list(hp_ec_images(data, span or Span(0, len(data), 0)))

    def test_signed_length_and_header_define_extent_at_any_offset(self):
        for size, load, offset in ((8192, 0x10040000, 13), (131072, 0x10080000, 8197),
                                   (251904, 0x10088000, 70001)):
            with self.subTest(size=size, load=load, offset=offset):
                image = hp_ec_image(size, load)
                data = bytes(offset) + image + b"unrelated trailing storage" * 400
                regions = self.detect(data)
                self.assertEqual(len(regions), 1)
                self.assertEqual(regions[0].span, Span(offset, len(image), offset))
                self.assertEqual(regions[0].format, "Nuvoton NPCE123x")
                self.assertIn("RSA-2048/SHA-256", regions[0].evidence)
                self.assertIn("vendor trust is not checked", regions[0].evidence)

    def test_model_string_is_optional_and_cannot_create_a_region(self):
        image = hp_ec_image(label=b"")
        regions = self.detect(image)
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0].format, "HP signed EC")
        self.assertEqual(self.detect(b"HP EC driver NPCE586h\0" * 400), [])
        fake = bytearray(image)
        fake[8:0x308] = bytes(768)
        self.assertEqual(self.detect(bytes(fake)), [])

    def test_bad_signature_key_header_payload_and_padding_are_rejected(self):
        image = bytearray(hp_ec_image())
        image[-100:] = b"\xff" * 100
        image = sign_hp_ec(image)
        for offset in (0, 4, 7, 8, 0x208, 0x30C, 0x314, 0x430, len(image) - 1):
            broken = bytearray(image)
            broken[offset] ^= 0x80
            with self.subTest(offset=offset):
                self.assertEqual(self.detect(bytes(broken)), [])
        for size in (7, 0x320, len(image) - 1):
            with self.subTest(truncated=size):
                self.assertEqual(self.detect(image[:size]), [])

    def test_declared_bounds_and_addresses_checked_even_when_signed(self):
        image = hp_ec_image()
        for offset, value in ((0x308, 1), (0x30C, 0), (0x30C, 0x10080001),
                              (0x30C, 0xFFFFF000), (0x310, 0x1007FFFE),
                              (0x310, 0x10090000), (0x314, 0),
                              (0x314, 0xFFFFFFFF), (0x318, 1)):
            broken = bytearray(image)
            struct.pack_into("<I", broken, offset, value)
            with self.subTest(offset=offset, value=value):
                self.assertEqual(self.detect(sign_hp_ec(broken)), [])

    def test_full_pkcs1_padding_and_sha256_identifier_are_required(self):
        image = hp_ec_image()
        encoded = bytearray(b"\x00\x01" + b"\xff" * 202 + b"\x00" +
                            bytes.fromhex("3031300d060960864801650304020105000420") +
                            hashlib.sha256(image[0x308:]).digest())
        for offset in (1, 200, 206, 220):
            broken = encoded.copy()
            broken[offset] ^= 1
            with self.subTest(offset=offset):
                self.assertEqual(self.detect(sign_hp_ec(bytearray(image), broken)), [])

    def test_invalid_rsa_integers_are_rejected_without_exceptions(self):
        image = hp_ec_image()
        modulus, _ = hp_ec_key()
        for offset, value in ((8, 0), (8, modulus & ~1), (8, 3),
                              (0x208, 0), (0x208, modulus), (0x208, (1 << 2048) - 1)):
            broken = bytearray(image)
            broken[offset:offset + 256] = value.to_bytes(256, "little")
            with self.subTest(offset=offset, value=value):
                self.assertEqual(self.detect(bytes(broken)), [])

    def test_signed_padding_retained_and_uncovered_padding_excluded(self):
        image = bytearray(hp_ec_image())
        image[-4096:] = b"\xff" * 4096
        image = sign_hp_ec(image)
        data = image + b"\xff" * 9424
        regions = self.detect(data)
        self.assertEqual(regions[0].span.size, len(image))
        self.assertEqual(data[:regions[0].span.size], image)

    def test_decoded_offsets_preserve_storage_mapping(self):
        image = hp_ec_image()
        data = bytes(17) + image
        regions = self.detect(data, Span(1234, len(data), None, "Decoded test buffer"))
        self.assertEqual(regions[0].span, Span(1251, len(image), None, "Decoded test buffer"))

    def test_two_identical_copies_remain_individually_exportable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cache = root / "cache"
            cache.mkdir()
            image = hp_ec_image()
            data = bytes(123) + image + bytes(2100) + image + bytes(999)
            source = root / "arbitrary-file-name.bin"
            source.write_bytes(data)
            tree = analyze(source, cache)
            regions = [tree.nodes[i] for i in tree.regions]
            self.assertEqual([n.name for n in regions], ["EC 1", "EC 2"])
            self.assertEqual([n.span.source_offset for n in regions], [123, 123 + len(image) + 2100])
            for node in regions:
                destination = root / (node.name + ".bin")
                export_bin(cache, tree, node.id, destination)
                self.assertEqual(destination.read_bytes(), image)
            export_zip(cache, tree, 0, root / "all.zip")
            with zipfile.ZipFile(root / "all.zip") as archive:
                for node in regions:
                    self.assertEqual(archive.read(f"{node.name}/{node.name}.bin"), image)
            self.assertEqual(source.read_bytes(), data)

    def test_compressed_ec_is_found_and_exports_exactly(self):
        from uefi_firmware import efi_compressor
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cache = root / "cache"
            cache.mkdir()
            image = hp_ec_image()
            raw = section(image)
            compressed = efi_compressor.EfiCompress(raw, len(raw))
            data = volume([firmware_file([section(struct.pack("<IB", len(raw), 1) + compressed, 1)])], 8192)
            source = root / "compressed.fd"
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
            self.assertEqual(source.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
