# SPDX-License-Identifier: GPL-2.0-or-later
"""STUSB4500 customer NVM (five 8-byte sectors), not executable firmware.

Implements the documented FTP sequence with bounded completion polling.
See ST's NVM reference and docs/PD.md. No automatic reset or write retries.
"""
import time
from .pd import PDIdentity, PDError
from .pd_i2c import discover


class STNVMDevice:
    SIZE = 40

    def __init__(self, bus, model=None):
        self.bus = bus
        self.power = model.nvm_power if model is not None else 0x80
        self._unlocked = False

    def identify(self):
        device = self.bus.read_register(0x2F, 1)
        # ID is reported, never compared against a list of approved silicon IDs.
        if device in (b"\x00", b"\xff"):
            raise PDError("Invalid STUSB device information")
        return PDIdentity(b"ST", device, b"", b"", "NVM")

    def connect(self):
        # ST's documented ADDR0/ADDR1 choices; don't unlock unrelated addresses.
        return discover(self.bus, range(0x28, 0x2C), self.identify)

    def _write(self, reg, value):
        self.bus.write_register(reg, bytes([value]))

    def _unlock(self, erase=False):
        self._write(0x95, 0x47)
        self._unlocked = True
        if erase:
            self._write(0x53, 0)
        if not self.power:
            self._write(0x96, 0x40)
        self._write(0x96, 0)
        time.sleep(.001)
        self._write(0x96, 0x40 | self.power)

    def _execute(self, opcode, sector=0):
        self._write(0x97, opcode)
        self._write(0x96, 0x50 | self.power | sector)
        deadline = time.monotonic() + 1
        while self.bus.read_register(0x96, 1)[0] & 0x10:
            if time.monotonic() >= deadline:
                self.bus._synchronized = False
                raise PDError("STUSB NVM command timed out; reconnect before continuing")
            time.sleep(.001)

    def read_block(self, address):
        if address not in range(0, self.SIZE, 8):
            raise ValueError("NVM read requires an 8-byte customer sector")
        if not self._unlocked:
            self._unlock()
        self._write(0x96, 0x40 | self.power)
        self._execute(0, address // 8)
        data = self.bus.read_register(0x53, 8)
        self._write(0x96, 0)
        return data

    @classmethod
    def validate_range(cls, size):
        if size != cls.SIZE:
            raise ValueError("STUSB customer NVM images must contain exactly 40 bytes")

    def read_flash(self, size, progress=lambda done, total: None):
        self.validate_range(size)
        data = bytearray()
        for offset in range(0, size, 8):
            data.extend(self.read_block(offset))
            progress(len(data), size)
        return bytes(data)

    def erase_flash(self, size, progress=lambda done, total: None):
        self.validate_range(size)
        self._unlock(erase=True)
        self._execute(0xFA)  # Select all five customer sectors for erase.
        self._execute(7)     # Soft program before the erase pulse.
        self._execute(5)
        progress(size, size)

    def write_flash(self, data, progress=lambda done, total: None):
        self.validate_range(len(data))
        if not self._unlocked:
            self._unlock()
        for offset in range(0, len(data), 8):
            self.bus.write_register(0x53, data[offset:offset + 8])
            self._write(0x96, 0x40 | self.power)
            self._execute(1)
            self._execute(6, offset // 8)
            progress(offset + 8, len(data))

    def verify_flash(self, expected, progress=lambda done, total: None):
        self.validate_range(len(expected))
        for offset in range(0, len(expected), 8):
            if self.read_block(offset) != expected[offset:offset + 8]:
                raise PDError(f"NVM verification failed at byte {offset}")
            progress(offset + 8, len(expected))

    def finish(self):
        if self._unlocked and self.bus._synchronized:
            self.bus.write_register(0x96, b"\x40\x00")
            self._write(0x95, 0)
            self._unlocked = False
