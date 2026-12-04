# SPDX-License-Identifier: GPL-2.0-or-later
"""Documented PD wire sequences against internal-memory target models."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from app.pd import PDError, PDConnection
from app.pd_ccg import CCGDevice
from app.pd_st import STNVMDevice
from app.pd_models import MODELS
from app.pd_operations import PDWorker
from app.pd_i2c import PDRegisterTransport


class NVMTarget:
    def __init__(self, power=0x80):
        self.address = 0x28
        self._synchronized = True
        self.memory = bytearray(range(40))
        self.buffer = bytes(8)
        self.loaded = None
        self.key = 0
        self.ctrl = self.opcode = 0
        self.ops = []
        self.corrupt = False
        self.power = power

    def read_register(self, reg, size, width=1):
        if reg == 0x2F:
            return b"\x39"  # No exact silicon-ID allowlist.
        if reg == 0x96:
            return bytes([self.ctrl])
        if reg == 0x53:
            return self.buffer
        raise AssertionError(f"Unexpected read 0x{reg:X}")

    def write_register(self, reg, data, width=1):
        if reg == 0x95:
            self.key = data[0]
        elif reg == 0x53:
            self.buffer = bytes(data)
        elif reg == 0x97:
            self.opcode = data[0]
        elif reg == 0x96:
            self.ctrl = data[0]
            if len(data) == 2:
                self.opcode = data[1]
            if self.ctrl & 0x10:
                assert self.key == 0x47 and self.ctrl & 0xC0 == 0x40 | self.power
                sector, op = self.ctrl & 7, self.opcode & 7
                self.ops.append((op, sector))
                if op == 0:
                    self.buffer = bytes(self.memory[sector * 8:sector * 8 + 8])
                    if self.corrupt:
                        self.buffer = bytes([self.buffer[0] ^ 1]) + self.buffer[1:]
                elif op == 1:
                    self.loaded = self.buffer
                elif op == 2:
                    assert self.opcode == 0xFA
                elif op == 5:
                    assert [x[0] for x in self.ops[-3:]] == [2, 7, 5]
                    self.memory[:] = b"\xff" * 40
                elif op == 6:
                    assert self.loaded is not None and len(self.loaded) == 8
                    self.memory[sector * 8:sector * 8 + 8] = self.loaded
                elif op != 7:
                    raise AssertionError(op)
                self.ctrl &= ~0x10
        else:
            raise AssertionError(reg)


class HPITarget:
    def __init__(self, model):
        self.address = 0x40
        self._synchronized = True
        self.model = model
        self.memory = bytes((i * 13 + 7) & 255 for i in range(model.capacity))
        self.last_boot = 39
        self.event = 0
        self.flash_mode = False
        self.row = 0
        self.commands = []
        self.bad_status = False

    def read_register(self, reg, size, width=2):
        assert width == 2
        if reg == 0:
            return b"\x81"
        if reg == 2:
            return b"\xA6\x91"
        if reg == 4:
            return self.last_boot.to_bytes(2, "little")
        if reg == 0x10:
            return bytes(range(24))
        if reg == 6:
            return bytes([bool(self.event)])
        if reg == 0x7E:
            return bytes([self.event, 0])
        if reg >= 0x200:
            offset = self.row * self.model.row_size + reg - 0x200
            assert size <= 64
            return self.memory[offset:offset + size]
        raise AssertionError(reg)

    def write_register(self, reg, data, width=2):
        assert width == 2
        self.commands.append((reg, data))
        if reg == 6:
            self.event = 0
        elif reg == 0x0A:
            self.flash_mode = data == b"P"
            self.event = 2
        elif reg == 0x0C:
            assert self.flash_mode and data[:2] == b"F\x00"
            self.row = int.from_bytes(data[2:], "little")
            assert self.row > self.last_boot
            self.event = 7 if self.bad_status else 3
        else:
            raise AssertionError(reg)


class InternalPDTests(unittest.TestCase):
    def test_plain_register_transport_does_not_use_ti_length_prefix(self):
        bus = object.__new__(PDRegisterTransport)
        bus.address = 0x40
        bus.write = Mock()
        bus.read = Mock(return_value=b"data")
        self.assertEqual(bus.read_register(0x200, 4, 2), b"data")
        bus.write.assert_called_once_with(0x40, b"\x00\x02")
        bus.write_register(0x0C, b"F\x00\x34\x01", 2)
        bus.write.assert_called_with(0x40, b"\x0C\x00F\x00\x34\x01")
        bus.write_register(0x95, b"\x47")
        bus.write.assert_called_with(0x40, b"\x95\x47")

    def test_st_full_read_erase_write_verify_and_relock(self):
        target = NVMTarget()
        pd = STNVMDevice(target)
        pd.connect()
        self.assertEqual(pd.read_flash(40), bytes(range(40)))
        pd.erase_flash(40)
        pd.verify_flash(b"\xff" * 40)
        image = bytes(reversed(range(40)))
        pd.write_flash(image)
        pd.verify_flash(image)
        pd.finish()
        self.assertEqual(target.memory, image)
        self.assertEqual(target.key, 0)
        self.assertEqual(target.ctrl, 0x40)
        self.assertEqual(target.opcode, 0)

    def test_st_corrupt_readback_is_not_success(self):
        target = NVMTarget()
        pd = STNVMDevice(target)
        target.corrupt = True
        with self.assertRaisesRegex(PDError, "verification failed"):
            pd.verify_flash(bytes(range(40)))
        pd.finish()
        self.assertEqual(target.key, 0)

    def test_st_worker_write_uses_fixed_geometry_and_closes_after_relock(self):
        model = next(m for m in MODELS if m.protocol == "st_nvm")
        target = NVMTarget()
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "nvm.bin"
            image.write_bytes(b"\xA5" * 40)
            worker = PDWorker("pd_write", "COM0", (3, 2), 0x28, 40, image_path=image, model=model)
            errors, done = [], []
            worker.failed.connect(errors.append)
            worker.finished.connect(lambda *args: done.append(target.key))
            with patch("app.pd_operations.PDRegisterTransport") as factory:
                factory.return_value.__enter__.return_value = target
                worker.run()
            self.assertEqual(errors, [])
            self.assertEqual(done, [0])
            self.assertEqual(target.memory, b"\xA5" * 40)

    def test_ccg_profiles_read_only_real_rows_and_preserve_bootloader(self):
        for model in (m for m in MODELS if m.protocol == "ccg_hpi"):
            with self.subTest(model=model.name):
                target = HPITarget(model)
                pd = CCGDevice(target, model)
                pd.connect()
                progress = []
                image = pd.read_flash(model.capacity, lambda *args: progress.append(args))
                self.assertEqual(pd.start, 40 * model.row_size)
                self.assertEqual(image, target.memory[pd.start:])
                self.assertEqual(progress[-1], (len(image), len(image)))
                pd.finish()
                self.assertFalse(target.flash_mode)
                self.assertFalse(any(reg == 0x0C and data[1] == 1 for reg, data in target.commands))
                with self.assertRaises(ValueError):
                    pd.read_block(0)

    def test_ccg_invalid_geometry_is_rejected_before_flash_mode(self):
        model = next(m for m in MODELS if m.protocol == "ccg_hpi")
        target = HPITarget(model)
        target.last_boot = 0xFFFF
        with self.assertRaisesRegex(PDError, "boundary"):
            CCGDevice(target, model).connect()
        self.assertEqual(target.commands, [])

    def test_ccg_error_does_not_return_a_fabricated_dump(self):
        model = next(m for m in MODELS if m.protocol == "ccg_hpi")
        target = HPITarget(model)
        pd = CCGDevice(target, model)
        pd.connect()
        target.bad_status = True
        with self.assertRaisesRegex(PDError, "status 0x07"):
            pd.read_flash(model.capacity)
        pd.finish()
        self.assertFalse(target.flash_mode)

    def test_ccg_connect_worker_reports_actual_readable_region(self):
        model = next(m for m in MODELS if m.protocol == "ccg_hpi")
        target = HPITarget(model)
        worker = PDWorker("pd_connect", "COM0", (3, 2), None, 0, model=model)
        errors, done = [], []
        worker.failed.connect(errors.append)
        worker.finished.connect(lambda action, result: done.append(result))
        with patch("app.pd_operations.PDRegisterTransport") as factory:
            factory.return_value.__enter__.return_value = target
            worker.run()
        self.assertEqual(errors, [])
        self.assertIsInstance(done[0], PDConnection)
        self.assertEqual(done[0].read_start, 40 * model.row_size)
        self.assertEqual(done[0].read_size, model.capacity - done[0].read_start)
        self.assertFalse(target.flash_mode)

    def test_all_st_profiles_read_erase_write_verify_and_relock(self):
        for model in (m for m in MODELS if m.protocol == "st_nvm"):
            with self.subTest(model=model.name):
                target = NVMTarget(model.nvm_power)
                pd = STNVMDevice(target, model)
                pd.connect()
                image = pd.read_flash(40)
                pd.erase_flash(40)
                pd.verify_flash(b"\xff" * 40)
                pd.write_flash(image)
                pd.verify_flash(image)
                pd.finish()
                self.assertEqual(target.memory, image)
                self.assertEqual(target.key, 0)

    def test_no_cleanup_commands_after_unknown_usb_outcome(self):
        model = next(m for m in MODELS if m.protocol == "ccg_hpi")
        for pd in (STNVMDevice(NVMTarget()), CCGDevice(HPITarget(model), model)):
            pd._unlocked = pd._flash_mode = True
            pd.bus._synchronized = False
            with patch.object(pd.bus, "write_register") as write:
                pd.finish()
            write.assert_not_called()
