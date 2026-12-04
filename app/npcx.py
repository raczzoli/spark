# SPDX-License-Identifier: GPL-2.0-or-later
"""NPCX flash via the combined Pico firmware, with no external debug tools."""
import re
from dataclasses import dataclass
from .ec import FlashError
from .transport import TransportError
from .npcx_models import npcx_model, validate_swd_pins

PAGE_SIZE, SECTOR_SIZE = 256, 4096


@dataclass(frozen=True)
class NpcxFlashProtocol:
    model: str
    identity: tuple[int, int]
    size: int
    sr1: int
    sr2: int
    name: str = "Nuvoton NPCX SPI NOR through SWD"
    program_method: str = "npcx_page"

    @property
    def writable(self):
        return not (self.sr1 & 0x1D or self.sr2 & 0xC0)


class NpcxEC:
    def __init__(self, bus, family, pins=(3, 2)):
        self.bus, self.model, self.pins = bus, npcx_model(family), pins
        self.identity = self.protocol = None

    def enter_and_identify(self):
        self.identity = self.protocol = None
        validate_swd_pins(*self.pins)
        caps = self.bus.command("CAPS").split()
        if not caps or caps[0] != "CAPS" or "NPCX_SWD1" not in caps[1:]:
            raise TransportError("Install the matching Pico UF2 with NPCX_SWD1 support.")
        answer = self.bus.command(f"NPCXOPEN {self.model.command} {self.pins[0]} {self.pins[1]}")
        match = re.fullmatch(r"NPCXOPEN DPIDR=([0-9A-F]{8}) SOC=([0-9A-F]{6}) JEDEC=([0-9A-F]{6}) SIZE=(\d+) SR1=([0-9A-F]{2}) SR2=([0-9A-F]{2})", answer)
        if not match:
            raise TransportError(f"Invalid NPCX identity response: {answer}")
        dp, soc, jedec = (int(match[i], 16) for i in (1, 2, 3))
        size, sr1, sr2 = int(match[4]), int(match[5], 16), int(match[6], 16)
        if dp not in (0x2BA01477, 0x4BA00477) or not self.model.accepts(soc, jedec, size):
            raise FlashError(f"NPCX identification does not match {self.model.name}: SOC={soc:06X}, JEDEC={jedec:06X}, size={size}")
        if sr1 & 1 or sr2 & 0x80:
            raise FlashError("NPCX flash is busy or suspended")
        self.identity = soc, jedec
        self.protocol = NpcxFlashProtocol(self.model.name, self.identity, size, sr1, sr2)
        return self.identity

    def flash_protocol(self, identity):
        if self.protocol is None or identity != self.identity:
            raise FlashError("NPCX identity changed")
        return self.protocol

    def _check_size(self, size):
        if self.protocol is None or size != self.protocol.size:
            raise FlashError("NPCX image/range must match the complete detected flash capacity")

    def _check_protocol(self, protocol):
        if not isinstance(protocol, NpcxFlashProtocol) or protocol != self.protocol:
            raise FlashError("NPCX flash protocol changed")
        if not protocol.writable:
            raise FlashError("NPCX flash is write-protected; automatic unprotection is not provided")

    def prepare_destructive(self):
        self._check_protocol(self.protocol)
        if self.bus.command("NPCXCHECK") != "NPCXCHECK OK":
            raise TransportError("NPCX session check was not acknowledged")

    def _read_page(self, address):
        answer = self.bus.command(f"NPCXREAD {address:06X}")
        match = re.fullmatch(r"NPCXREAD ([0-9A-F]{6}) ([0-9A-F]{512})", answer)
        if not match or int(match[1], 16) != address:
            raise TransportError(f"Invalid NPCX page response at 0x{address:06X}")
        return bytes.fromhex(match[2])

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
        for address in range(0, size, SECTOR_SIZE):
            command = f"NPCXERASE {address:06X}"
            if self.bus.command(command) != command + " OK":
                raise TransportError(f"NPCX erase was not acknowledged at 0x{address:06X}")
            progress(address + SECTOR_SIZE, size)

    def write_flash(self, data, protocol, progress=lambda done, total: None):
        self._check_size(len(data))
        self._check_protocol(protocol)
        for address in range(0, len(data), PAGE_SIZE):
            page = data[address:address + PAGE_SIZE]
            if page != b"\xff" * PAGE_SIZE:
                prefix = f"NPCXWRITE {address:06X}"
                if self.bus.command(f"{prefix} {page.hex().upper()}") != prefix + " OK":
                    raise TransportError(f"NPCX write was not acknowledged at 0x{address:06X}")
            progress(address + PAGE_SIZE, len(data))

    def verify_flash(self, expected, progress=lambda done, total: None):
        self._check_size(len(expected))
        for address in range(0, len(expected), PAGE_SIZE):
            actual = self._read_page(address)
            wanted = expected[address:address + PAGE_SIZE]
            if actual != wanted:
                offset = next(i for i, (a, b) in enumerate(zip(actual, wanted)) if a != b)
                raise FlashError(f"NPCX verification failed at 0x{address + offset:06X}")
            progress(address + PAGE_SIZE, len(expected))
