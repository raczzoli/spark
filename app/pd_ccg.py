# SPDX-License-Identifier: GPL-2.0-or-later
"""CCG HPI read, row erase, programming and firmware validation.

Register/command definitions: Infineon HPI API. Event handling and address
framing are also documented by the upstream fwupd CCGx implementation.
See docs/PD.md for sources and the boundary of the saved binary.
"""
import time
from .pd import PDIdentity, PDError
from .pd_i2c import discover
from .pd_ccg_image import metadata_slot, validate_image
from .transport import TransportError


class CCGDevice:
    def __init__(self, bus, model):
        self.bus, self.model = bus, model
        self.width = 2
        self.start = self.size = None
        self._flash_mode = False
        self.identity = None
        self._boot_ready = False
        self._sequence_updates = {}
        self._programmed_slots = ()

    @property
    def has_sequence_updates(self):
        return bool(self._sequence_updates)

    def read_reg(self, reg, count=1):
        return self.bus.read_register(reg, count, self.width)

    def write_reg(self, reg, data):
        self.bus.write_register(reg, data, self.width)

    def identify(self):
        mode = self.read_reg(0)[0]
        # These profiles use HPI v2. Reject incompatible framing, not silicon IDs.
        if not mode & 0x80 or mode & 3 == 3:
            raise PDError("Controller does not expose the 16-bit CCG HPI register interface")
        silicon = self.read_reg(2, 2)
        if silicon in (bytes(2), b"\xff\xff"):
            raise PDError("Invalid CCG silicon information")
        last_row = int.from_bytes(self.read_reg(4, 2), "little")
        start = (last_row + 1) * self.model.row_size
        if not 0 < start <= self.model.capacity - 3 * self.model.row_size:
            raise PDError("Invalid CCG bootloader boundary")
        self.start, self.size = start, self.model.capacity - start
        versions = self.read_reg(0x10, 24)
        fw = mode & 3
        version = versions[fw * 8:fw * 8 + 8]
        # HPI silicon ID is a part identifier, not a unique per-device UID.
        self.identity = PDIdentity(b"CY", silicon, version, b"", ("BOOT", "FW1", "FW2")[fw])
        return self.identity

    def connect(self):
        return discover(self.bus, (0x08, 0x40, 0x42, *range(8, 0x78)), self.identify)

    def _clear_events(self):
        deadline = time.monotonic() + 1
        while self.read_reg(6)[0] & 1:
            self.read_reg(0x7E, 2)
            self.write_reg(6, b"\x01")
            if time.monotonic() >= deadline:
                raise PDError("CCG device events did not clear")

    def _command(self, reg, data, expected, allowed=()):
        self._clear_events()
        self.write_reg(reg, data)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if self.read_reg(6)[0] & 1:
                code, length = self.read_reg(0x7E, 2)
                self.write_reg(6, b"\x01")
                if code >= 0x80:
                    if code == 0x80:
                        self._flash_mode = self._boot_ready = False
                        raise PDError("CCG reset during the operation; reconnect")
                    continue
                if code not in (expected, *allowed) or length:
                    raise PDError(f"CCG command 0x{reg:04X} returned status 0x{code:02X}, length {length}")
                return code
            time.sleep(.005)
        self.bus._synchronized = False
        raise PDError("CCG command timed out; reconnect before continuing")

    def prepare(self):
        self._command(0x0A, b"P", 2)
        self._flash_mode = True
        time.sleep(.02)

    def prepare_write(self):
        """Request bootloader, then verify identity and region before any write."""
        original, region = self.identity, (self.start, self.size)
        if original is None:
            raise PDError("Identify the CCG controller before programming")
        if original.mode != "BOOT":
            self.finish()
            self._clear_events()
            self.write_reg(7, b"J")
            self._flash_mode = False
            time.sleep(.15)
            deadline = time.monotonic() + 5
            while True:
                try:
                    if self.read_reg(0)[0] & 3 == 0:
                        break
                    if self.read_reg(6)[0] & 1:
                        code = self.read_reg(0x7E, 2)[0]
                        self.write_reg(6, b"\x01")
                        if 0 < code < 0x80 and code != 2:
                            raise PDError(f"CCG bootloader request failed with status 0x{code:02X}")
                except TransportError as exc:
                    if not self.bus._synchronized or str(exc) not in ("ERR ADDRESS_NACK", "ERR DATA_NACK"):
                        raise
                if time.monotonic() >= deadline:
                    raise PDError("CCG did not enter its HPI bootloader. Reconnect if its I2C address changed. Hybrid secondary-base firmware requires its own update flow.")
                time.sleep(.02)
        identity = self.identify()
        if identity.fingerprint != original.fingerprint or (self.start, self.size) != region:
            raise PDError("CCG identity or bootloader boundary changed; connect again before programming")
        if identity.mode != "BOOT":
            raise PDError("CCG firmware must be in bootloader mode before programming")
        self.prepare()
        self._boot_ready = True
        self._sequence_updates.clear()
        return identity

    def read_block(self, address):
        if self.start is None or not self.start <= address <= self.model.capacity - self.model.row_size:
            raise ValueError("CCG read is outside the accessible firmware region")
        if address % self.model.row_size:
            raise ValueError("CCG read requires a complete flash row")
        if not self._flash_mode:
            self.prepare()
        self._command(0x0C, b"F\x00" + (address // self.model.row_size).to_bytes(2, "little"), 3)
        return b"".join(self.read_reg(0x200 + off, min(64, self.model.row_size - off))
                        for off in range(0, self.model.row_size, 64))

    def read_flash(self, size, progress=lambda done, total: None):
        if size != self.model.capacity:
            raise ValueError("CCG capacity must match the selected model")
        data = bytearray()
        for address in range(self.start, self.model.capacity, self.model.row_size):
            data.extend(self.read_block(address))
            progress(len(data), self.size)
        return bytes(data)

    def check_image(self, image):
        return validate_image(image, self.start, self.model.capacity, self.model.row_size)

    def _require_bootloader(self):
        if not self._boot_ready or self.identity.mode != "BOOT":
            raise PDError("Enter the CCG bootloader before erasing or programming")

    def _other_sequence(self, address, sequence_offset):
        other = self.model.capacity - (2 if address == self.model.capacity - self.model.row_size else 1) * self.model.row_size
        number = 2 if other == self.model.capacity - 2 * self.model.row_size else 1
        # Validation is read-only. Invalid firmware contributes sequence zero.
        code = self._command(0x0B, bytes([number]), 2, allowed=(8,))
        if code == 8:
            return 0
        row = self.read_block(other)
        slot = metadata_slot(row, other, number, self.model.row_size)
        if slot is None or slot.sequence_offset != sequence_offset:
            raise PDError("CCG bootloader reports an unsupported metadata layout")
        return slot.sequence

    def _write_row(self, address, data):
        self._require_bootloader()
        row_size = self.model.row_size
        if len(data) != row_size or address % row_size or not self.start <= address <= self.model.capacity - row_size:
            raise ValueError("CCG programming requires a complete accessible flash row")
        for offset in range(0, row_size, 62):
            self.write_reg(0x200 + offset, data[offset:offset + 62])
        self._command(0x0C, b"F\x01" + (address // row_size).to_bytes(2, "little"), 2)
        actual = self.read_block(address)
        self._sequence_updates.pop(address, None)
        if actual == data:
            return
        if address in (self.model.capacity - row_size, self.model.capacity - 2 * row_size):
            # Some bootloaders replace only the sequence counter. Verify its
            # documented value and every other byte; never ignore metadata.
            for offset in (row_size - 64 + 28, row_size - 128 + 20):
                if actual[:offset] == data[:offset] and actual[offset + 4:] == data[offset + 4:]:
                    value = (self._other_sequence(address, offset) + 1) & 0xFFFFFFFF
                    if actual[offset:offset + 4] == value.to_bytes(4, "little"):
                        self._sequence_updates[address] = offset, actual[offset:offset + 4]
                        return
        raise PDError(f"CCG row verification failed at flash address 0x{address:08X}")

    def erase_flash(self, size, progress=lambda done, total: None):
        self._require_bootloader()
        if size != self.model.capacity:
            raise ValueError("CCG capacity must match the selected model")
        row = self.model.row_size
        metadata = (self.model.capacity - row, self.model.capacity - 2 * row)
        # Invalidate both boot records before modifying any firmware body.
        order = (*metadata, *range(self.start, self.model.capacity - 2 * row, row))
        for index, address in enumerate(order, 1):
            self._write_row(address, bytes(row))
            progress(index * row, self.size)

    def write_flash(self, image, progress=lambda done, total: None):
        self._require_bootloader()
        image, slots = self.check_image(image)
        row = self.model.row_size
        # Body first. Commit boot metadata last, preserving the image's preferred
        # copy when firmware uses boot-sequence priority.
        meta = [self.model.capacity - row, self.model.capacity - 2 * row]
        priority = {s.address: (s.sequence, -s.number) for s in slots}
        meta.sort(key=lambda address: priority.get(address, (-1, 0)))
        addresses = (*range(self.start, self.model.capacity - 2 * row, row), *meta)
        for index, address in enumerate(addresses, 1):
            data = image[address - self.start:address - self.start + row]
            # A cleared row was already verified during erase.
            if any(data):
                self._write_row(address, data)
            progress(index * row, self.size)
        self._programmed_slots = slots

    def verify_flash(self, expected, progress=lambda done, total: None):
        if len(expected) != self.size:
            raise ValueError("CCG verification requires the complete firmware region")
        row = self.model.row_size
        for offset in range(0, self.size, row):
            address = self.start + offset
            block = bytearray(expected[offset:offset + row])
            if address in self._sequence_updates:
                index, value = self._sequence_updates[address]
                block[index:index + 4] = value
            if self.read_block(address) != block:
                raise PDError(f"CCG verification failed at flash address 0x{address:08X}")
            progress(offset + row, self.size)

    def validate_firmware(self):
        for slot in self._programmed_slots:
            self._command(0x0B, bytes([slot.number]), 2)

    def finish(self):
        # Never queue another target command after a lost USB response.
        if self._flash_mode and self.bus._synchronized:
            self._command(0x0A, b"\x00", 2)
            self._flash_mode = False
        self._boot_ready = False
