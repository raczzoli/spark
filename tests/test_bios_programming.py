import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

from app.bios import BiosTree, Span, export_programming_bin, export_rebuilt_bin, export_zip
from app.bios_parser import analyze
from app.bios_programming import inspect_image
from tests.bios_fixtures import (ccg_image, hp_ec_image, ite_image, microchip_image, nds32_image,
                                ene_banked_image, microchip_v0_image, tagged_microchip_image)
from tests.bios_container_fixtures import hp_pss_image


def ccg_flash():
    data = bytearray(ccg_image())
    struct.pack_into("<II", data, 0, 0x20002000, 0x81)
    data[0x80:0x84] = bytes.fromhex("00b500bd")
    return bytes(data)


class BiosProgrammingTests(unittest.TestCase):
    def test_tagged_microchip_keeps_tags_and_non_firmware_data(self):
        data = tagged_microchip_image()
        self.assertTrue(inspect_image(data, 'EC').available)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / 'input.bin', root / 'cache'
            cache.mkdir()
            source.write_bytes(data)
            tree = analyze(source, cache)
            ec = [tree.nodes[i] for i in tree.regions if tree.nodes[i].name == 'EC']
            self.assertEqual(len(ec), 1)
            self.assertEqual(ec[0].span.size, len(data))
            export_programming_bin(cache, tree, ec[0].id, root / 'EC.bin')
            self.assertEqual((root / 'EC.bin').read_bytes(), data)

    def test_microchip_missing_corrupt_or_out_of_bounds_boot_records_are_rejected(self):
        from app.mec_image import crc8
        data = tagged_microchip_image()
        for at in (0, 3, 0x200 + 64, 0x200 + 150):
            corrupt = bytearray(data)
            corrupt[at] ^= 1
            self.assertFalse(inspect_image(corrupt, 'EC').available)
        corrupt = bytearray(data)
        tag = (len(data) >> 8).to_bytes(3, 'little')
        corrupt[4:8] = tag + bytes([crc8(tag)])
        self.assertFalse(inspect_image(corrupt, 'EC').available)
        self.assertTrue(inspect_image(data[:64 * 1024], 'EC').available)  # all referenced bytes still present
        self.assertFalse(inspect_image(data[:32 * 1024], 'EC').available)

    def test_microchip_reconstruction_preserves_every_unmapped_byte(self):
        from app.bios_microchip import rebuild_v0
        import hashlib
        old = microchip_v0_image()
        new = bytearray(old)
        new[400] ^= 0x80
        new[-64:-32] = hashlib.sha256(new[128:-64]).digest()
        for offset in (0x200, 0x1700):
            base = tagged_microchip_image(old, offset=offset)
            rebuilt = rebuild_v0(new, base)
            self.assertEqual(len(rebuilt), len(base))
            self.assertEqual(rebuilt[:offset], base[:offset])
            self.assertEqual(rebuilt[offset:offset + len(new)], new)
            self.assertEqual(rebuilt[offset + len(new):], base[offset + len(new):])
            self.assertTrue(inspect_image(rebuilt, 'EC').available)

    def test_microchip_reconstruction_refuses_ambiguous_mismatched_and_corrupt_inputs(self):
        from app.bios_microchip import rebuild_v0
        from app.mec_image import crc8
        component = microchip_v0_image()
        base = tagged_microchip_image(component)
        for bad in (microchip_v0_image(length=0x8000), microchip_v0_image(load=0xB0000),
                    component[:-1], component + b'UNMAPPED DATA'):
            with self.assertRaises(ValueError):
                rebuild_v0(bad, base)
        two = bytearray(base)
        offset = 0x10000
        tag = (offset >> 8).to_bytes(3, 'little')
        two[4:8] = tag + bytes([crc8(tag)])
        two[offset:offset + len(component)] = component
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            rebuild_v0(component, two)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / 'component.bin', root / 'cache'
            cache.mkdir()
            source.write_bytes(component)
            tree = analyze(source, cache)
            ec = tree.regions[0]
            dump, target = root / 'base.bin', root / 'result.bin'
            dump.write_bytes(base)
            target.write_bytes(b'PRESERVE')
            with self.assertRaisesRegex(ValueError, 'preserve'):
                export_rebuilt_bin(cache, tree, ec, dump, dump)
            self.assertEqual(dump.read_bytes(), base)
            dump.write_bytes(b'INVALID')
            with self.assertRaises(ValueError):
                export_rebuilt_bin(cache, tree, ec, dump, target)
            self.assertEqual(target.read_bytes(), b'PRESERVE')

    def test_ene_boot_profile_and_descriptor_bound_a_larger_reservation(self):
        from app.bios_regions import ene_images
        for size in (128 * 1024, 160 * 1024):
            data = ene_banked_image(size, reset=0xF00, application=0x3456)
            self.assertTrue(inspect_image(data, 'EC').available)
            large = data + b'\xff' * (512 * 1024 - size)
            detected = list(ene_images(large, Span(123456, len(large), 123456), bounded=True))
            self.assertEqual([r.span.size for r in detected], [size])
            self.assertEqual(detected[0].span.offset, 123456)
            self.assertFalse(inspect_image(large, 'EC').available)
            self.assertEqual(list(ene_images(data, Span(0, size, 0))), [])
        self.assertTrue(inspect_image(ene_banked_image(descriptor=False), 'EC').available)

    def test_ene_rejects_strings_generic_vectors_bad_lengths_and_damaged_boot_header(self):
        data = ene_banked_image()
        for offset in (0, 0xF41, 0xF80, 0xF87, 0x1000, 0x900E):
            corrupt = bytearray(data)
            corrupt[offset] ^= 0xFF
            self.assertFalse(inspect_image(corrupt, 'EC').available, hex(offset))
        no_header = ene_banked_image(descriptor=False) + b'\xff' * (352 * 1024)
        from app.bios_regions import ene_images
        self.assertEqual(list(ene_images(no_header, Span(0, len(no_header), 0), bounded=True)), [])

    def test_raw_ite_images_include_non_power_of_two_chip_sizes(self):
        for data in (ite_image(), ite_image(crc=False), nds32_image()):
            with self.subTest(size=len(data)):
                result = inspect_image(data, "EC")
                self.assertTrue(result.available, result.description)
                self.assertIn(f"{len(data):,}", result.description)

    def test_a_short_crc_mirror_or_guessed_padding_is_not_a_complete_flash_image(self):
        short = ite_image(127 * 1024, mirror_kib=127)
        for data in (short, short + b"\xff" * 1024,
                     ite_image() + b"\xff" * (384 * 1024), bytes(128 * 1024)):
            self.assertFalse(inspect_image(data, "EC").available)

    def test_valid_hp_signatures_do_not_establish_a_flash_layout(self):
        # 493.2 KiB HP component: 492 KiB signed code plus the RSA/PSS header.
        for data in (hp_ec_image(), hp_pss_image(492 * 1024)):
            self.assertFalse(inspect_image(data, "EC").available)
            self.assertIn("RAM", inspect_image(data, "EC").description)
            padded = data.ljust(512 * 1024, b"\xff")
            self.assertFalse(inspect_image(padded, "EC").available)

    def test_microchip_component_and_pd_image_without_bootloader_are_not_chip_dumps(self):
        self.assertFalse(inspect_image(microchip_image(), "EC").available)
        self.assertFalse(inspect_image(ccg_image(), "USB-PD").available)
        self.assertTrue(inspect_image(ccg_flash(), "USB-PD").available)
        corrupt = bytearray(ccg_flash())
        corrupt[0x2100] ^= 1
        self.assertFalse(inspect_image(corrupt, "USB-PD").available)

    def test_programming_bin_and_zip_revalidate_bytes_and_omit_components(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / "input.bin", root / "cache"
            cache.mkdir()
            image = ite_image()
            hp = hp_ec_image()
            source.write_bytes(image + hp)
            tree = analyze(source, cache)
            regions = [tree.nodes[i] for i in tree.regions]
            self.assertEqual(len(regions), 2)
            good = next(n for n in regions if n.programming)
            bad = next(n for n in regions if not n.programming)
            export_programming_bin(cache, tree, good.id, root / "EC.bin")
            self.assertEqual((root / "EC.bin").read_bytes(), image)
            bad.programming = True  # Cached claims cannot bypass byte validation.
            tree.save(cache)
            loaded = BiosTree.load(cache)
            target = root / "existing.bin"
            target.write_bytes(b"PRESERVE")
            with self.assertRaisesRegex(ValueError, "signed HP"):
                export_programming_bin(cache, loaded, bad.id, target)
            self.assertEqual(target.read_bytes(), b"PRESERVE")
            export_zip(cache, loaded, 0, root / "program.zip", programming=True)
            with zipfile.ZipFile(root / "program.zip") as archive:
                manifest = json.loads(archive.read("tree.json"))
                self.assertEqual(manifest["export_mode"], "programming")
                records = {n["id"]: n for n in manifest["nodes"]}
                self.assertEqual(records[bad.id]["files"], {})
                self.assertFalse(records[bad.id]["programming"])
                path = records[good.id]["files"]["node"]["path"]
                self.assertEqual(archive.read(path), image)
                self.assertIn("signed HP", archive.read("EXPORT.txt").decode())
                self.assertEqual(sum(p.endswith(".bin") for p in archive.namelist()), 1)


if __name__ == "__main__":
    unittest.main()
