# SPDX-License-Identifier: GPL-2.0-or-later
"""MEC flash via the combined Pico firmware, with no external debug tools."""
import re
from dataclasses import dataclass
from .ec import FlashError
from .transport import TransportError
from .page_flash import PageFlash
from .mec_models import mec_model, MecSelection, INTEGRATED_FLASH_SIZE, INTEGRATED_FLASH_JEDEC
from .npcx_models import validate_swd_pins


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


class MecEC(PageFlash):
    device_name = command_prefix = "MEC"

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

    def _check_size(self, size):
        if self.protocol is None or size != self.protocol.size:
            raise FlashError("MEC image/range must match the selected flash region")

    def _check_protocol(self, protocol):
        if not isinstance(protocol, MecFlashProtocol) or protocol != self.protocol:
            raise FlashError("MEC flash protocol changed")
        if not protocol.writable:
            raise FlashError("MEC flash is write-protected; automatic unprotection is not provided")
