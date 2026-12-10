# SPDX-License-Identifier: GPL-2.0-or-later
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

from app.bios import (BiosTree, Span, export_programming_bin, export_rebuilt_bin, export_zip, read_span)
from app.bios_ami import raw_areas
from app.bios_ccg import rebuild as rebuild_ccg
from app.bios_compal import ec_records
from app.bios_parser import analyze
from app.bios_programming import inspect_image
from app.bios_regions import ite_images
from tests.bios_container_fixtures import ami_layout_image, ami_package
from tests.bios_fixtures import (ccg_update_payload, ene_banked_image, fdm_image, iflash_image,
                                ite_image, nds32_image)
from tests.test_bios_programming import ccg_flash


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


class ExpansionTests(unittest.TestCase):
    def test_ami_mixed_address_modes_have_one_verified_offset_mapping(self):
        image = nds32_image(256 * 1024)
        for prefix in (0, 2048, 719):
            data = bytes(prefix) + ami_layout_image(image, mixed=True)
            self.assertEqual([(o, n) for o, n, _ in raw_areas(data)], [(prefix + 0x3000, len(image))])
        broken = bytearray(ami_layout_image(image, mixed=True))
        # A third, inconsistent physical mapping must not be accepted.
        struct.pack_into('<Q', broken, 72 + 44 + 24, 0xF0003000)
        self.assertEqual(list(raw_areas(broken)), [])

    def test_nds32_crc_handles_mirror_length_and_rejects_bad_code_and_vectors(self):
        for kib in (128, 180, 188):
            image = nds32_image(256 * 1024, crc_kib=kib)
            span = Span(321, len(image), 321)
            regions = list(ite_images(image, span, bounded=True))
            self.assertEqual([(r.span, r.format) for r in regions], [(span, 'ITE NDS32 EC')])
            for at in (0, 5000):
                corrupt = bytearray(image)
                corrupt[at] ^= 0x80
                self.assertEqual(list(ite_images(corrupt, span, bounded=True)), [])
            self.assertEqual(list(ite_images(image, span)), [])
            self.assertFalse(inspect_image(image, 'EC').available)

    def test_complete_ite_bounds_are_revalidated_for_bin_and_zip(self):
        short = ite_image(127 * 1024, mirror_kib=127)
        full = short + bytes(range(256)) * 4
        images = [iflash_image('EC_IMG', full), fdm_image([(0x17000, full, 1)]),
                  ami_package([('controller', '/EC', [full[:65536], full[65536:]])])]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for i, image in enumerate(images):
                source, cache = root / 'random.bin', root / str(i)
                source.write_bytes(image)
                cache.mkdir()
                tree = analyze(source, cache)
                node = next(tree.nodes[i] for i in tree.regions if tree.nodes[i].name == 'EC')
                self.assertTrue(node.programming)
                self.assertIsNotNone(node.boundary)
                tree.save(cache)
                tree = BiosTree.load(cache)
                export_programming_bin(cache, tree, node.id, root / 'EC.bin')
                self.assertEqual((root / 'EC.bin').read_bytes(), full)
                export_zip(cache, tree, 0, root / 'all.zip', programming=True)
                with zipfile.ZipFile(root / 'all.zip') as archive:
                    manifest = json.loads(archive.read('tree.json'))
                    record = next(n for n in manifest['nodes'] if n['name'] == 'EC')
                    self.assertEqual(archive.read(record['files']['node']['path']), full)
                # A forged cached claim or a valid but unrelated enclosing
                # context must not turn a short mirror into a chip BIN.
                tree.nodes[node.id].boundary_kind = 'unknown'
                with self.assertRaises(ValueError):
                    export_programming_bin(cache, tree, node.id, root / 'EC.bin')
                self.assertEqual((root / 'EC.bin').read_bytes(), full)
        self.assertFalse(inspect_image(full, 'EC').available)

    def test_container_corruption_revokes_full_ite_export(self):
        full = ite_image(127 * 1024, mirror_kib=127) + b'\xff' * 1024
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / 'source.bin', root / 'cache'
            cache.mkdir()
            source.write_bytes(fdm_image([(0x17000, full, 1)]))
            tree = analyze(source, cache)
            node = next(tree.nodes[i] for i in tree.regions if tree.nodes[i].name == 'EC')
            with (cache / 'data.bin').open('r+b') as stream:
                stream.seek(0xE0000 + 28 + 52)
                stream.write(b'\0' * 32)  # invalidate the enclosing hash
            with self.assertRaises(ValueError):
                export_programming_bin(cache, tree, node.id, root / 'EC.bin')
            self.assertFalse((root / 'EC.bin').exists())

    def test_compal_directory_exports_ec_without_other_controller_data(self):
        ec = ene_banked_image(descriptor=False)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for i, (prefix, page) in enumerate(((0, 1), (579, 7))):
                data = bytes(prefix) + compal_image(ec, page)
                self.assertEqual(list(ec_records(data)), [(prefix, prefix + page * 4096, len(ec))])
                source, cache = root / 'unrelated.bin', root / str(i)
                cache.mkdir()
                source.write_bytes(data)
                tree = analyze(source, cache)
                nodes = [tree.nodes[n] for n in tree.regions if tree.nodes[n].name == 'EC']
                self.assertEqual(len(nodes), 1)
                self.assertEqual(read_span(cache, nodes[0].span), ec)
                export_programming_bin(cache, tree, nodes[0].id, root / 'EC.bin')
                self.assertEqual((root / 'EC.bin').read_bytes(), ec)

    def test_compal_bad_map_or_controller_is_not_an_ec_image(self):
        data = compal_image(ene_banked_image())
        for at in (17, 18, 20, 256 + 12, 272 + 12, 272 + 10):
            bad = bytearray(data)
            bad[at] = 0
            self.assertEqual(list(ec_records(bad)), [], at)
        self.assertEqual(list(ec_records(data[:-1])), [])
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'fake.bin'
            source.write_bytes(compal_image(bytes(160 * 1024)))
            tree = analyze(source, root)
            self.assertFalse(any(tree.nodes[i].name == 'EC' for i in tree.regions))

    def test_ccg_rebuild_preserves_bootloader_unmapped_rows_and_other_slot(self):
        base = ccg_flash()
        update = ccg_update_payload()
        self.assertEqual(rebuild_ccg(update, base), base)
        changed = bytearray(update)
        changed[0x1000] ^= 0x10
        changed[-64] = (-sum(changed[:0x5000])) & 255
        rebuilt = rebuild_ccg(bytes(changed), base)
        self.assertEqual(rebuilt[:0x2000], base[:0x2000])
        self.assertEqual(rebuilt[0x2000:0x7000], changed[:0x5000])
        self.assertEqual(rebuilt[0x7000:-64], base[0x7000:-64])
        self.assertTrue(inspect_image(rebuilt, 'USB-PD').available)

    def test_ccg_two_bank_update_preserves_the_other_bank_and_rejects_different_start(self):
        base = bytearray(ccg_flash())
        start, size, row = 0x9000, 0x4000, 256
        body = bytearray((i % 247 for i in range(size)))
        struct.pack_into('<II', body, 0, 0x20003000, start + 0x101)
        base[start:start + size] = body
        meta = len(base) - 2 * row + row - 64
        base[meta:meta + 64] = bytes(64)
        base[meta] = (-sum(body)) & 255
        struct.pack_into('<H', base, meta + 5, start // row - 1)
        struct.pack_into('<I', base, meta + 9, size)
        base[meta + 22:meta + 24] = b'YC'
        update = bytearray(base[start:-row])
        update[1000] ^= 0x40
        update[-64] = (-sum(update[:size])) & 255
        result = rebuild_ccg(bytes(update), bytes(base))
        self.assertEqual(result[:start], base[:start])
        self.assertEqual(result[start:start + size], update[:size])
        self.assertEqual(result[start + size:meta], base[start + size:meta])
        self.assertEqual(result[meta + 64:], base[meta + 64:])
        self.assertEqual(len(result), len(base))
        with self.assertRaises(ValueError):
            rebuild_ccg(bytes(update), ccg_flash())

    def test_ccg_if_metadata_rebuild_keeps_full_chip_bytes(self):
        from tests.bios_fixtures import ccg_image
        for row in (128, 256):
            base = bytearray(ccg_image(row_size=row, modern=True))
            struct.pack_into('<II', base, 0, 0x20002000, 0x81)
            base[0x80:0x84] = bytes.fromhex('00b500bd')
            self.assertEqual(rebuild_ccg(bytes(base[0x2000:]), bytes(base)), base)

    def test_ccg_rebuild_rejects_damaged_mismatched_and_unmapped_data(self):
        base, update = ccg_flash(), ccg_update_payload()
        for at in (0, 1000, len(update) - 42, 0x8000):
            bad = bytearray(update)
            bad[at] ^= 0x40
            with self.assertRaises(ValueError):
                rebuild_ccg(bytes(bad), base)
        with self.assertRaises(ValueError):
            rebuild_ccg(update, base[8192:])
        # Same length does not establish a matching linked firmware slot.
        from tests.bios_fixtures import ccg_image
        other = bytearray(ccg_image(64 * 1024))
        struct.pack_into('<II', other, 0, 0x20002000, 0x81)
        other[0x80:0x84] = bytes.fromhex('00b500bd')
        # This geometry actually shares the same linked code extent: the base
        # supplies capacity; reconstruction must preserve that capacity.
        self.assertEqual(len(rebuild_ccg(update, bytes(other))), len(other))

    def test_ccg_rebuild_worker_api_retains_source_and_base(self):
        base, component = ccg_flash(), ccg_update_payload()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, dump = root / 'source.bin', root / 'base.bin'
            source.write_bytes(component)
            dump.write_bytes(base)
            tree = analyze(source, root)
            node = next(tree.nodes[i] for i in tree.regions if tree.nodes[i].name == 'USB-PD')
            export_rebuilt_bin(root, tree, node.id, dump, root / 'rebuilt.bin')
            self.assertEqual((root / 'rebuilt.bin').read_bytes(), base)
            self.assertEqual(dump.read_bytes(), base)
            self.assertEqual(source.read_bytes(), component)
