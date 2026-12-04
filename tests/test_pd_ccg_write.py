# SPDX-License-Identifier: GPL-2.0-or-later
"""CCG programming against independent HPI target and ROM validation models."""
from pathlib import Path
import tempfile
import struct
import unittest
from unittest.mock import patch, Mock
from app.pd import PDError, PDConnection
from app.pd_ccg import CCGDevice
from app.pd_ccg_image import validate_image
from app.pd_models import MODELS
from app.pd_operations import PDWorker
from app.transport import TransportError
from tests.pd_ccg_target import CCGTarget


MODELS_CCG = tuple(m for m in MODELS if m.protocol == 'ccg_hpi')


class CCGProgrammingTests(unittest.TestCase):
    def device(self, model=None, **kwargs):
        target = CCGTarget(model or MODELS_CCG[0], **kwargs)
        device = CCGDevice(target, target.model)
        device.connect()
        return target, device

    def test_all_profiles_read_erase_restore_verify_and_validate_both_copies(self):
        for model in MODELS_CCG:
            for counters in (False, True):
                with self.subTest(model=model.name, counters=counters):
                    target, device = self.device(model, counters=counters)
                    original = device.read_flash(model.capacity)
                    device.check_image(original)
                    device.prepare_write()
                    device.erase_flash(model.capacity)
                    device.verify_flash(bytes(device.size))
                    self.assertFalse(target.valid(1))
                    self.assertFalse(target.valid(2))
                    device.write_flash(original)
                    device.verify_flash(original)
                    device.validate_firmware()
                    self.assertTrue(target.valid(1))
                    self.assertTrue(target.valid(2))
                    self.assertGreater(target.sequence(1), target.sequence(2))
                    self.assertEqual(target.memory[:target.start], target.initial_bootloader)
                    self.assertTrue(all(addr >= target.start for addr, _ in target.row_writes))
                    device.finish()
                    self.assertFalse(target.flash_mode)
                    self.assertEqual(target.mode, 0)

    def test_crc_metadata_and_controller_counters_on_both_row_sizes(self):
        for model in (MODELS_CCG[0], MODELS_CCG[1]):
            target, device = self.device(model, modern=True, counters=True)
            original = device.read_flash(model.capacity)
            device.check_image(original)
            device.prepare_write()
            device.erase_flash(model.capacity)
            device.write_flash(original)
            device.verify_flash(original)
            device.validate_firmware()
            self.assertTrue(target.valid(1) and target.valid(2))

    def test_metadata_is_invalidated_first_and_committed_after_firmware_body(self):
        target, device = self.device(counters=True)
        image = device.read_flash(target.capacity)
        device.prepare_write()
        device.erase_flash(target.capacity)
        self.assertEqual([addr for addr, _ in target.row_writes[:2]],
                         [target.metadata_address(1), target.metadata_address(2)])
        self.assertTrue(all(not any(row) for addr, row in target.row_writes[2:]))
        device.write_flash(image)
        self.assertEqual([addr for addr, _ in target.row_writes[-2:]],
                         [target.metadata_address(2), target.metadata_address(1)])

    def test_full_flash_file_normalizes_to_firmware_region(self):
        target, device = self.device()
        full = bytes(target.memory)
        image, slots = device.check_image(full)
        self.assertEqual(image, full[target.start:])
        self.assertEqual(len(slots), 2)

    def test_checksums_invalid_ranges_and_unknown_metadata_fail_before_flash_writes(self):
        for modern in (False, True):
            target, device = self.device(modern=modern)
            image = bytearray(target.memory[target.start:])
            image[3] ^= 1
            with self.assertRaisesRegex(PDError, 'checksum'):
                device.check_image(image)
            with self.assertRaisesRegex(PDError, 'metadata'):
                device.check_image(bytes(device.size))
            with self.assertRaises(PDError):
                device.check_image(bytes(17))
            self.assertEqual(target.row_writes, [])

    def test_bootloader_rejection_never_erases(self):
        target, device = self.device()
        target.boot_refused = True
        with self.assertRaisesRegex(PDError, 'bootloader request failed'):
            device.prepare_write()
        self.assertEqual(target.row_writes, [])

    def test_marked_metadata_with_bad_bounds_is_rejected(self):
        target, device = self.device()
        original = bytearray(target.memory[target.start:])
        offset = target.metadata_address(1) - target.start + target.row_size - 64
        for size in (0, target.capacity, 0xFFFFFFFF):
            image = bytearray(original)
            struct.pack_into('<I', image, offset + 9, size)
            with self.assertRaisesRegex(PDError, 'invalid address range'):
                device.check_image(image)
        self.assertEqual(target.row_writes, [])

    def test_overlapping_images_with_valid_checksums_are_rejected(self):
        target, device = self.device()
        image = bytearray(target.memory[target.start:])
        offset = target.metadata_address(2) - target.start + target.row_size - 64
        struct.pack_into('<H', image, offset + 5, target.last_boot)
        struct.pack_into('<I', image, offset + 9, 12 * target.row_size)
        image[offset] = (-sum(image[:12 * target.row_size])) & 255
        with self.assertRaisesRegex(PDError, 'overlap'):
            device.check_image(image)

    def test_final_controller_validation_failure_is_not_reported_as_success(self):
        target, device = self.device()
        image = device.read_flash(target.capacity)
        device.prepare_write()
        device.erase_flash(target.capacity)
        device.write_flash(image)
        device.verify_flash(image)
        target.validation_fail = True
        with self.assertRaisesRegex(PDError, 'status 0x08'):
            device.validate_firmware()

    def test_reset_during_flash_access_clears_session_and_does_not_queue_exit(self):
        target, device = self.device()
        device.prepare()
        target.reset_during_read = True
        with self.assertRaisesRegex(PDError, 'reset during'):
            device.read_block(device.start)
        count = len(target.commands)
        device.finish()
        self.assertEqual(len(target.commands), count)

    def test_worker_erase_verifies_region_and_preserves_bootloader(self):
        target, _device = self.device(counters=True)
        worker = PDWorker('pd_erase', 'COM0', (3, 2), 0x40, target.capacity,
                          model=target.model, memory_range=(target.start, target.capacity - target.start))
        errors, done = [], []
        worker.failed.connect(errors.append)
        worker.finished.connect(lambda action, result: done.append(result))
        with patch('app.pd_operations.PDRegisterTransport') as transport:
            transport.return_value.__enter__.return_value = target
            worker.run()
        self.assertEqual(errors, [])
        self.assertEqual(done[0].identity.mode, 'BOOT')
        self.assertFalse(target.valid(1) or target.valid(2))
        self.assertEqual(target.memory[:target.start], target.initial_bootloader)
        self.assertFalse(target.flash_mode)

    def test_geometry_change_during_reset_never_erases(self):
        target, device = self.device()
        target.last_boot += 1
        with self.assertRaisesRegex(PDError, 'boundary changed'):
            device.prepare_write()
        self.assertEqual(target.row_writes, [])

    def test_app_mode_and_bootloader_rows_cannot_be_written(self):
        target, device = self.device()
        with self.assertRaisesRegex(PDError, 'bootloader'):
            device.erase_flash(target.capacity)
        device.prepare_write()
        with self.assertRaises(ValueError):
            device._write_row(0, bytes(target.row_size))
        self.assertEqual(target.row_writes, [])

    def test_incorrect_controller_sequence_is_not_ignored(self):
        target, device = self.device(counters=True)
        device.prepare_write()
        target.bad_counter = True
        with self.assertRaisesRegex(PDError, 'row verification failed'):
            device.erase_flash(target.capacity)
        self.assertEqual(len(target.row_writes), 1)

    def test_corrupt_body_stops_before_metadata_commit(self):
        target, device = self.device()
        image = device.read_flash(target.capacity)
        device.prepare_write()
        device.erase_flash(target.capacity)
        target.corrupt_address = target.start
        with self.assertRaisesRegex(PDError, 'row verification failed'):
            device.write_flash(image)
        self.assertFalse(target.valid(1) or target.valid(2))

    def test_unknown_write_outcome_never_retries_or_queues_cleanup(self):
        target, device = self.device()
        device.prepare_write()
        target.lose_write_reply = True
        with self.assertRaises(TransportError):
            device.erase_flash(target.capacity)
        count = len(target.commands)
        device.finish()
        self.assertEqual(len(target.commands), count)
        self.assertEqual(len(target.row_writes), 1)

    def test_command_timeout_marks_transport_unknown(self):
        target, device = self.device()
        device.prepare()
        target.hang = True
        clock = Mock()
        clock.monotonic.side_effect = range(100)
        with patch('app.pd_ccg.time', clock), self.assertRaisesRegex(PDError, 'timed out'):
            device.read_block(device.start)
        self.assertFalse(target._synchronized)

    def test_worker_can_restore_its_own_region_backup_and_reports_bootloader_identity(self):
        target, _device = self.device(counters=True)
        image = bytes(target.memory[target.start:])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'original.bin'
            path.write_bytes(image)
            worker = PDWorker('pd_write', 'COM0', (3, 2), 0x40, target.capacity,
                              image_path=path, model=target.model, memory_range=(target.start, len(image)))
            errors, done, phases = [], [], []
            worker.failed.connect(errors.append)
            worker.finished.connect(lambda action, result: done.append(result))
            worker.phase.connect(phases.append)
            with patch('app.pd_operations.PDRegisterTransport') as transport:
                transport.return_value.__enter__.return_value = target
                worker.run()
            self.assertEqual(errors, [])
            self.assertEqual(phases, ['Erase', 'Programming', 'Verification'])
            self.assertIsInstance(done[0], PDConnection)
            self.assertEqual(done[0].identity.mode, 'BOOT')
            self.assertEqual(done[0].read_size, len(image))
            self.assertFalse(target.flash_mode)

    def test_worker_rejects_bad_image_before_bootloader_entry(self):
        target, _device = self.device()
        image = bytearray(target.memory[target.start:])
        image[0] ^= 1
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'bad.bin'
            path.write_bytes(image)
            worker = PDWorker('pd_write', 'COM0', (3, 2), 0x40, target.capacity,
                              image_path=path, model=target.model, memory_range=(target.start, len(image)))
            errors = []
            worker.failed.connect(errors.append)
            with patch('app.pd_operations.PDRegisterTransport') as transport:
                transport.return_value.__enter__.return_value = target
                worker.run()
            self.assertIn('checksum', errors[0])
            self.assertFalse(any(reg == 7 for reg, _data in target.commands))
            self.assertEqual(target.row_writes, [])
