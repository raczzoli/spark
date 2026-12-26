# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared 256-byte flash commands for the MEC and NPCX Pico engines."""
import re

from .ec import FlashError
from .transport import TransportError

PAGE_SIZE = 256
SECTOR_SIZE = 4096


class PageFlash:
    """Drivers identify the chip and supply _check_size and _check_protocol.

    The protocol check includes write protection and runs before erase or write.
    """
    address_width = 6
    sector_size = SECTOR_SIZE
    command_prefix: str
    device_name: str

    def flash_protocol(self, identity):
        if self.protocol is None or identity != self.identity:
            raise FlashError(f"{self.device_name} identity changed")
        return self.protocol

    def prepare_destructive(self):
        self._check_protocol(self.protocol)
        command = f"{self.command_prefix}CHECK"
        if self.bus.command(command) != command + " OK":
            raise TransportError(f"{self.device_name} session check was not acknowledged")

    def _read_page(self, address):
        command = f"{self.command_prefix}READ {address:0{self.address_width}X}"
        answer = self.bus.command(command)
        echo, _, payload = answer.rpartition(" ")
        if echo != command or not re.fullmatch(r"[0-9A-F]{512}", payload):
            raise TransportError(f"Invalid {self.device_name} page response at 0x{address:06X}")
        return bytes.fromhex(payload)

    def read_flash(self, size, progress=lambda done, total: None):
        self._check_size(size)
        data = bytearray()
        for address in range(0, size, PAGE_SIZE):
            data.extend(self._read_page(address))
            progress(address + PAGE_SIZE, size)
        return bytes(data)

    def erase_flash(self, size, protocol, progress=lambda done, total: None):
        self._check_size(size)
        self._check_protocol(protocol)
        for address in range(0, size, self.sector_size):
            command = f"{self.command_prefix}ERASE {address:0{self.address_width}X}"
            if self.bus.command(command) != command + " OK":
                raise TransportError(f"{self.device_name} erase was not acknowledged at 0x{address:06X}")
            progress(address + self.sector_size, size)

    def write_flash(self, data, protocol, progress=lambda done, total: None):
        self._check_size(len(data))
        self._check_protocol(protocol)
        for address in range(0, len(data), PAGE_SIZE):
            page = data[address:address + PAGE_SIZE]
            if page != b"\xff" * PAGE_SIZE:
                prefix = f"{self.command_prefix}WRITE {address:0{self.address_width}X}"
                if self.bus.command(f"{prefix} {page.hex().upper()}") != prefix + " OK":
                    raise TransportError(f"{self.device_name} write was not acknowledged at 0x{address:06X}")
            progress(address + PAGE_SIZE, len(data))

    def verify_flash(self, expected, progress=lambda done, total: None):
        self._check_size(len(expected))
        for address in range(0, len(expected), PAGE_SIZE):
            actual = self._read_page(address)
            wanted = expected[address:address + PAGE_SIZE]
            if actual != wanted:
                offset = next(i for i, (a, b) in enumerate(zip(actual, wanted)) if a != b)
                raise FlashError(f"{self.device_name} verification failed at 0x{address + offset:06X}")
            progress(address + PAGE_SIZE, len(expected))
