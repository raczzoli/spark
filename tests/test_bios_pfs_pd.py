# SPDX-License-Identifier: GPL-2.0-or-later
"""Package boundaries take precedence over inferred CCG flash capacity."""
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from app.bios import BiosTree, Span, export_bin, export_zip, read_span
from app.bios_parser import analyze
from app.bios_regions import ccg_payload
from tests.bios_container_fixtures import dell_envelope
from tests.bios_fixtures import ccg_update_payload as cropped_ccg, named_pfs


class PFSControllerTests(unittest.TestCase):
    def test_partial_ccg_keeps_declared_bytes_for_both_metadata_layouts(self):
        for capacity in (64 * 1024, 128 * 1024):
            for row in (128, 256):
                for modern in (False, True):
                    with self.subTest(capacity=capacity, row=row, modern=modern):
                        payload = cropped_ccg(capacity, row, modern)
                        span = Span(719, len(payload), None, 'Decoded')
                        region = ccg_payload(payload, span)
                        self.assertIsNotNone(region)
                        self.assertEqual(region.span, span)
                        self.assertIn('exact enclosing payload', region.evidence)
                        broken = bytearray(payload)
                        broken[1000] ^= 0x40
                        self.assertIsNone(ccg_payload(broken, span))
                        self.assertIsNone(ccg_payload(payload[:-1], span))

    def test_pfs_targets_and_identical_payloads_survive_cache_and_exports(self):
        for compressed in (False, True):
            for revision in (1, 2):
                with self.subTest(compressed=compressed, revision=revision), tempfile.TemporaryDirectory() as td:
                    root = Path(td)
                    payload = cropped_ccg(64 * 1024)
                    data = named_pfs([('Other component', b'Q' * 32768),
                                      ('Port Controller 0', payload), ('Port Controller 1', payload),
                                      ('Embedded Controller', b'X' * 8192),
                                      ('Backup Embedded Controller', b'Y' * 8208),
                                      ('Embedded Controller', b'Z' * 8192),
                                      ('Backup Embedded Controller', b'W' * 8208)], revision)
                    if compressed:
                        data = dell_envelope(data)
                    source, cache = root / 'unrelated.bin', root / 'cache'
                    source.write_bytes(data)
                    cache.mkdir()
                    tree = analyze(source, cache)
                    tree.save(cache)
                    tree = BiosTree.load(cache)
                    pd = [tree.nodes[i] for i in tree.regions if tree.nodes[i].name.startswith('USB-PD')]
                    ec = [tree.nodes[i] for i in tree.regions if tree.nodes[i].name.startswith('EC')]
                    self.assertEqual(len(pd), 2)
                    self.assertEqual(len(ec), 4)
                    self.assertIn('Backup Embedded Controller', ec[1].display_name)
                    self.assertIn('variant 1', ec[0].display_name)
                    self.assertIn('variant 2', ec[2].display_name)
                    for i, node in enumerate(pd):
                        self.assertEqual(read_span(cache, node.span), payload)
                        self.assertIn(f'Port Controller {i}', node.display_name)
                        export_bin(cache, tree, node.id, root / f'pd-{i}.bin')
                        self.assertEqual((root / f'pd-{i}.bin').read_bytes(), payload)
                    self.assertIn('identical payload', pd[1].display_name)
                    self.assertIn('identical to USB-PD 1', pd[1].note)
                    export_zip(cache, tree, 0, root / 'all.zip')
                    with zipfile.ZipFile(root / 'all.zip') as archive:
                        manifest = json.loads(archive.read('tree.json'))
                        entries = [r for r in manifest['nodes'] if r['name'].startswith('USB-PD')]
                        self.assertEqual(len(entries), 2)
                        for record, node in zip(entries, pd):
                            self.assertEqual(record['display_name'], node.display_name)
                            self.assertEqual(archive.read(record['files']['node']['path']), payload)
                    self.assertEqual(source.read_bytes(), data)

    def test_invalid_partial_record_cannot_borrow_neighbor_bytes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            good = cropped_ccg()
            bad = bytearray(good)
            bad[1200] ^= 1
            data = named_pfs([('Unrelated', b'Q' * 32768), ('Invalid port', bytes(bad)),
                              ('Valid port', good)])
            source, cache = root / 'anonymous.bin', root / 'cache'
            source.write_bytes(data)
            cache.mkdir()
            tree = analyze(source, cache)
            pd = [tree.nodes[i] for i in tree.regions if tree.nodes[i].name.startswith('USB-PD')]
            self.assertEqual(len(pd), 1)
            self.assertIn('Valid port', pd[0].display_name)
            self.assertEqual(read_span(cache, pd[0].span), good)

    def test_standalone_export_is_recognized_without_missing_flash_prefix(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            payload = cropped_ccg()
            source, cache = root / 'export.bin', root / 'cache'
            source.write_bytes(payload)
            cache.mkdir()
            tree = analyze(source, cache)
            self.assertEqual([tree.nodes[i].name for i in tree.regions], ['USB-PD'])
            self.assertEqual(read_span(cache, tree.nodes[tree.regions[0]].span), payload)


if __name__ == '__main__':
    unittest.main()
