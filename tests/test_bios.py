# SPDX-License-Identifier: GPL-2.0-or-later
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
import uuid
import zlib
from unittest.mock import patch
import zipfile

from app.bios import BiosTree, Node, Span, export_bin, export_zip, read_span
from app.bios_parser import analyze
from tests.bios_fixtures import FILE_GUID, firmware_file, intel_image, pfs_image, section, volume


class BiosTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.source = self.root / "image.bin"

    def parse(self, data):
        self.source.write_bytes(data)
        tree = analyze(self.source, self.cache)
        self.assertEqual(self.source.read_bytes(), data)
        self.assertEqual(tree.sha256, hashlib.sha256(data).hexdigest())
        self.assertEqual(read_span(self.cache, tree.nodes[0].span), data)
        loaded = BiosTree.load(self.cache)
        self.assertEqual(tree, loaded)
        for node in tree.nodes:
            for span in (node.span, node.body):
                if span and span.source_offset is not None:
                    self.assertEqual(read_span(self.cache, span), data[span.source_offset:span.source_offset + span.size])
        return tree

    def test_unknown_data_is_retained_and_exportable(self):
        data = bytes(range(256)) * 31
        tree = self.parse(data)
        self.assertEqual(tree.format, "Raw binary")
        self.assertEqual(len(tree.regions), 1)
        self.assertEqual(tree.nodes[tree.regions[0]].name, "Unidentified image")
        destination = self.root / "raw.bin"
        export_bin(self.cache, tree, 1, destination)
        self.assertEqual(destination.read_bytes(), data)

    def test_files_sections_names_offsets_and_body_are_distinct(self):
        payload = b"\x00BINARY\xffPAYLOAD\x01" * 8
        file = firmware_file([section(payload)])
        tree = self.parse(volume([file, file]))
        files = [node for node in tree.nodes if node.name == "ExampleDriver"]
        # Includes UI-name sections; select the file nodes.
        files = [node for node in files if node.kind.startswith("Firmware file")]
        self.assertEqual(len(files), 2)
        self.assertNotEqual(files[0].span.source_offset, files[1].span.source_offset)
        for node in files:
            self.assertEqual(read_span(self.cache, node.span), file)
            self.assertEqual(read_span(self.cache, node.body), file[24:])
            self.assertEqual(node.guid, FILE_GUID)
        node = next(n for n in tree.nodes if n.kind == "Section · Raw")
        self.assertEqual(read_span(self.cache, node.span), section(payload))
        self.assertEqual(read_span(self.cache, node.body), payload)

    def test_compressed_data_has_no_input_offset_and_original_is_preserved(self):
        from uefi_firmware import efi_compressor
        payload = section(b"DECOMPRESSED CONTENT" * 20)
        compressed = efi_compressor.EfiCompress(payload, len(payload))
        body = struct.pack("<IB", len(payload), 1) + compressed
        tree = self.parse(volume([firmware_file([section(body, 1)])]))
        decoded = next(n for n in tree.nodes if n.kind == "Decoded buffer")
        self.assertEqual(read_span(self.cache, decoded.span), payload)
        for node in tree.descendants(decoded.id):
            self.assertIsNone(node.span.source_offset)
            self.assertEqual(node.span.space, "Decompressed data")
        raw = next(n for n in tree.nodes if n.kind == "Section · Compression")
        self.assertEqual(read_span(self.cache, raw.span), section(body, 1))

    def test_intel_regions_include_only_present_entries_and_keep_unmapped_bytes(self):
        data = intel_image()
        tree = self.parse(data)
        regions = {n.name: n for n in tree.nodes if n.kind == "Flash region"}
        self.assertEqual(set(regions), {"Flash descriptor", "BIOS", "Intel ME", "EC"})
        self.assertEqual(regions["EC"].span.source_offset, 6 * 4096)
        self.assertEqual(read_span(self.cache, regions["EC"].span), data[6 * 4096:7 * 4096])
        self.assertTrue(any(n.name == "ExampleDriver" for n in tree.descendants(regions["BIOS"].id)))
        self.assertTrue(any(n.name.startswith("Unmapped data") for n in tree.nodes))

    def test_truncated_intel_ranges_match_between_the_tree_and_exports(self):
        data = intel_image()[:3 * 4096 + 37]
        tree = self.parse(data)
        raw = {n.name: n for n in tree.nodes if n.kind == "Flash region"}
        exports = {tree.nodes[i].name: tree.nodes[i] for i in tree.regions}
        self.assertEqual(raw["Intel ME"].span, exports["Intel ME / CSME"].span)
        self.assertEqual(raw["BIOS"].span, exports["BIOS"].span)
        self.assertEqual(read_span(self.cache, exports["BIOS"].span), data[2 * 4096:])
        self.assertIn("incomplete", exports["BIOS"].kind)
        self.assertNotIn("EC", raw)
        self.assertNotIn("EC", exports)
        self.assertTrue(any("Region 8 lies outside" in warning for warning in tree.warnings))

    def test_multiple_volumes_after_unknown_prefix_and_between_gaps(self):
        first = volume([firmware_file([section(b"one")])])
        second = volume([firmware_file([section(b"two")])])
        data = b"PREFIX".ljust(128, b"\x00") + first + b"\xff" * 256 + second
        tree = self.parse(data)
        volumes = [n for n in tree.nodes if n.kind == "UEFI volume"]
        self.assertEqual([n.span.source_offset for n in volumes], [128, 128 + 4096 + 256])

    def test_truncation_and_invalid_headers_do_not_invent_full_components(self):
        data = volume([firmware_file([section(b"truncated")])])[:150]
        tree = self.parse(data)
        self.assertTrue(tree.warnings or tree.format == "Raw binary")
        for n in tree.nodes:
            if n.span and n.span.source_offset is not None:
                self.assertLessEqual(n.span.source_offset + n.span.size, len(data))
        malformed = bytearray(data)
        struct.pack_into("<Q", malformed, 32, 0xFFFFFFFFFFFFFFFF)
        self.parse(bytes(malformed))

    def test_zip_hierarchy_manifest_hashes_and_duplicate_names(self):
        file = firmware_file([section(b"test data")], name="../../CON")
        tree = self.parse(volume([file, file]))
        # The low-level export still supports internal tree inspection; normal
        # user exports are restricted to semantic regions (tested separately).
        tree.regions = None
        output = self.root / "all.zip"
        export_zip(self.cache, tree, 0, output)
        with zipfile.ZipFile(output) as archive:
            names = archive.namelist()
            self.assertEqual(len(names), len(set(name.casefold() for name in names)))
            self.assertTrue(all(not name.startswith("/") and ".." not in name.split("/") for name in names))
            manifest = json.loads(archive.read("tree.json"))
            self.assertEqual(len(manifest["nodes"]), len(tree.nodes))
            for record in manifest["nodes"]:
                for kind, entry in record["files"].items():
                    data = archive.read(entry["path"])
                    span = tree.nodes[record["id"]].span if kind == "node" else tree.nodes[record["id"]].body
                    self.assertEqual(data, read_span(self.cache, span))
                    self.assertEqual(hashlib.sha256(data).hexdigest(), entry["sha256"])
        chosen = next(n for n in tree.nodes if n.kind.startswith("Firmware file"))
        export_zip(self.cache, tree, chosen.id, output)
        with zipfile.ZipFile(output) as archive:
            manifest = json.loads(archive.read("tree.json"))
            self.assertEqual([n["id"] for n in manifest["nodes"]], [n.id for n in tree.descendants(chosen.id)])
            self.assertNotIn(0, [n["id"] for n in manifest["nodes"]])

    def test_export_uses_snapshot_when_source_changes(self):
        tree = self.parse(b"original contents")
        self.source.write_bytes(b"changed contents")
        output = self.root / "snapshot.bin"
        export_bin(self.cache, tree, 0, output)
        self.assertEqual(output.read_bytes(), b"original contents")

    def test_empty_oversized_and_export_limits(self):
        self.source.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "empty"):
            analyze(self.source, self.cache)
        with self.source.open("wb") as stream:
            stream.truncate(128 * 1024 * 1024 + 1)
        with self.assertRaisesRegex(ValueError, "128 MiB"):
            analyze(self.source, self.cache)
        tree = self.parse(b"12345")
        with patch("app.bios.MAX_EXPORT", 2), self.assertRaisesRegex(ValueError, "1 GiB"):
            export_zip(self.cache, tree, 0, self.root / "limited.zip")
        self.assertFalse((self.root / "limited.zip").exists())

    def test_incomplete_cached_data_is_rejected(self):
        self.parse(b"hello")
        (self.cache / "data.bin").write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            BiosTree.load(self.cache)

    def test_invalid_cached_region_ids_are_rejected(self):
        tree = self.parse(b"hello")
        valid = tree.regions[0]
        for regions in ([], [valid, valid], [999999], [True], ["1"], [0], {}):
            tree.regions = regions
            tree.save(self.cache)
            with self.subTest(regions=regions), self.assertRaisesRegex(ValueError, "region list"):
                BiosTree.load(self.cache)

    def test_deep_zip_paths_remain_bounded_and_keep_full_names_in_manifest(self):
        tree = self.parse(b"data")
        tree.nodes = [Node(i, i - 1 if i else None, "Long component name " * 10, "Component",
                           Span(0, 4, 0)) for i in range(49)]
        tree.regions = None
        output = self.root / "deep.zip"
        export_zip(self.cache, tree, 0, output)
        with zipfile.ZipFile(output) as archive:
            self.assertLess(max(map(len, archive.namelist())), 240)
            manifest = json.loads(archive.read("tree.json"))
            self.assertEqual(manifest["nodes"][-1]["name"], tree.nodes[-1].name)

    def test_capsule_preserves_header_and_exposes_embedded_volume(self):
        fv = volume([firmware_file([section(b"capsule test")])])
        cap = uuid.UUID("539182b9-abb5-4391-b69a-e3a943f72fcc").bytes_le
        cap += struct.pack("<III", 28, 0, 28 + len(fv)) + fv
        tree = self.parse(cap + b"OUTSIDE THE CAPSULE")
        self.assertEqual(tree.format, "UEFI capsule")
        capsule = next(n for n in tree.nodes if n.kind == "UEFI capsule")
        self.assertEqual(read_span(self.cache, capsule.span), cap)
        self.assertEqual(read_span(self.cache, capsule.body), fv)
        firmware_volume = next(n for n in tree.nodes if n.kind == "UEFI volume")
        self.assertEqual(firmware_volume.span.source_offset, 28)

    def test_pfs_section_keeps_header_payload_and_signature(self):
        data = pfs_image(b"PFS PAYLOAD")
        tree = self.parse(data)
        node = next(n for n in tree.nodes if n.kind == "PFS section")
        self.assertEqual(read_span(self.cache, node.span), data[16:-16])
        self.assertEqual(read_span(self.cache, node.body), b"PFS PAYLOAD")
        self.assertEqual(node.guid, FILE_GUID)
        signature = next(n for n in tree.descendants(node.id) if n.span and n.span.size == 4)
        self.assertEqual(read_span(self.cache, signature.span), b"SIGN")
        self.assertIsNotNone(signature.span.source_offset)

    def test_dell_wrapper_is_decompressed_as_data_without_execution(self):
        pfs = pfs_image(b"DUMP CONTENT")
        compressed = zlib.compress(pfs)
        data = b"MZ" + bytes(126) + struct.pack("<I", len(compressed))
        data += bytes.fromhex("AA EE AA 76 1B EC BB 20 F1 E6 51 00") + compressed
        tree = self.parse(data)
        decoded = next(n for n in tree.nodes if n.kind == "Decoded buffer")
        self.assertEqual(read_span(self.cache, decoded.span), pfs)
        self.assertIsNone(decoded.span.source_offset)


if __name__ == "__main__":
    unittest.main()
