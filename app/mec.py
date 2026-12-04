# SPDX-License-Identifier: GPL-2.0-or-later
"""MEC flash via the combined Pico firmware, with no external debug tools."""
import re
from dataclasses import dataclass
from .ec import FlashError
from .transport import TransportError
from .mec_models import mec_model, MecSelection, INTEGRATED_FLASH_SIZE, INTEGRATED_FLASH_JEDEC
from .npcx_models import validate_swd_pins

PAGE_SIZE, SECTOR_SIZE = 256, 4096


@dataclass(frozen=True)
class MecFlashProtocol:
    model: str
    identity: tuple[int, int]
    size: int
    sr1: int
    sr2: int
    sr3: int
    capacity: int
    offset: int
    cs: int
    name: str = "Microchip MEC SPI NOR through SWD"
    program_method: str = "mec_page"

    @property
    def writable(self):
        return not (self.sr1 & 0x1D or self.sr2 & 0xC0 or self.sr3 & 4)


class MecEC:
    address_width = 6
    command_prefix = "MEC"
    sector_size = SECTOR_SIZE
    def __init__(self, bus, family, pins=(3, 2), selection=None):
        self.bus, self.model, self.pins = bus, mec_model(family), pins
        self.selection = MecSelection("dedicated") if selection is None else selection
        self.identity = self.protocol = None

    def enter_and_identify(self):
        self.identity = self.protocol = None
        if self.model.name == "MEC1503":
            raise ValueError("MEC1503 requires automatic EC image detection.")
        validate_swd_pins(*self.pins)
        if self.selection != MecSelection("dedicated"):
            raise ValueError("This MEC profile uses the complete integrated 512 KiB flash.")
        self.selection.validate(self.model)
        selection = self.selection
        caps = self.bus.command("CAPS").split()
        if not caps or caps[0] != "CAPS" or "MEC_SWD1" not in caps[1:]:
            raise TransportError("Install the matching Pico UF2 with MEC_SWD1 support.")
        answer = self.bus.command(f"MECOPEN {self.model.name} {self.pins[0]} {self.pins[1]} {selection.cs} {selection.offset:08X} {selection.size:08X}")
        match = re.fullmatch(r"MECOPEN DPIDR=([0-9A-F]{8}) SOC=([0-9A-F]{8}) JEDEC=([0-9A-F]{6}) CAPACITY=(\d+) OFFSET=(\d+) SIZE=(\d+) CS=([01]) SR1=([0-9A-F]{2}) SR2=([0-9A-F]{2}) SR3=([0-9A-F]{2})", answer)
        if not match:
            raise TransportError(f"Invalid MEC identity response: {answer}")
        dp, soc, jedec = (int(match[i], 16) for i in (1, 2, 3))
        capacity, offset, size, cs = (int(match[i]) for i in (4, 5, 6, 7))
        sr1, sr2, sr3 = (int(match[i], 16) for i in (8, 9, 10))
        if dp not in (0x2BA01477, 0x4BA00477) or not self.model.accepts(soc, jedec, capacity):
            raise FlashError(f"MEC identification does not match {self.model.name}: SOC={soc:06X}, JEDEC={jedec:06X}, size={size}")
        if jedec != INTEGRATED_FLASH_JEDEC or capacity != INTEGRATED_FLASH_SIZE:
            raise FlashError("The detected flash does not match the model's integrated SST25PF040C.")
        expected_size = selection.size or capacity
        if (size != expected_size or offset != selection.offset or cs != selection.cs or
                size > capacity or offset > capacity - size):
            raise FlashError("MEC flash region differs from the selected layout")
        if jedec == 0x620613 and (sr2 or sr3):
            raise FlashError("Invalid SST25PF040C status registers")
        if sr1 & 1 or sr2 & 0x80:
            raise FlashError("MEC flash is busy or suspended")
        self.identity = soc, jedec
        self.protocol = MecFlashProtocol(self.model.name, self.identity, size, sr1, sr2, sr3, capacity, offset, cs)
        return self.identity

    def flash_protocol(self, identity):
        if self.protocol is None or identity != self.identity:
            raise FlashError("MEC identity changed")
        return self.protocol

    def _check_size(self, size):
        if self.protocol is None or size != self.protocol.size:
            raise FlashError("MEC image/range must match the selected flash region")

    def _check_protocol(self, protocol):
        if not isinstance(protocol, MecFlashProtocol) or protocol != self.protocol:
            raise FlashError("MEC flash protocol changed")
        if not protocol.writable:
            raise FlashError("MEC flash is write-protected; automatic unprotection is not provided")

    def prepare_destructive(self):
        self._check_protocol(self.protocol)
        command = f"{self.command_prefix}CHECK"
        if self.bus.command(command) != command + " OK":
            raise TransportError("MEC session check was not acknowledged")

    def _read_page(self, address):
        answer = self.bus.command(f"{self.command_prefix}READ {address:0{self.address_width}X}")
        match = re.fullmatch(self.command_prefix + r"READ ([0-9A-F]{" + str(self.address_width) + r"}) ([0-9A-F]{512})", answer)
        if not match or int(match[1], 16) != address:
            raise TransportError(f"Invalid MEC page response at 0x{address:06X}")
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
        for address in range(0, size, self.sector_size):
            command = f"{self.command_prefix}ERASE {address:0{self.address_width}X}"
            if self.bus.command(command) != command + " OK":
                raise TransportError(f"MEC erase was not acknowledged at 0x{address:06X}")
            progress(address + self.sector_size, size)

    def write_flash(self, data, protocol, progress=lambda done, total: None):
        self._check_size(len(data))
        self._check_protocol(protocol)
        for address in range(0, len(data), PAGE_SIZE):
            page = data[address:address + PAGE_SIZE]
            if page != b"\xff" * PAGE_SIZE:
                prefix = f"{self.command_prefix}WRITE {address:0{self.address_width}X}"
                if self.bus.command(f"{prefix} {page.hex().upper()}") != prefix + " OK":
                    raise TransportError(f"MEC write was not acknowledged at 0x{address:06X}")
            progress(address + PAGE_SIZE, len(data))

    def verify_flash(self, expected, progress=lambda done, total: None):
        self._check_size(len(expected))
        for address in range(0, len(expected), PAGE_SIZE):
            actual = self._read_page(address)
            wanted = expected[address:address + PAGE_SIZE]
            if actual != wanted:
                offset = next(i for i, (a, b) in enumerate(zip(actual, wanted)) if a != b)
                raise FlashError(f"MEC verification failed at 0x{address + offset:06X}")
            progress(address + PAGE_SIZE, len(expected))
