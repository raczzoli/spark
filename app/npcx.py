# SPDX-License-Identifier: GPL-2.0-or-later
"""NPCX flash via the combined Pico firmware, with no external debug tools."""
import re
from dataclasses import dataclass
from .ec import FlashError
from .transport import TransportError
from .page_flash import PageFlash
from .npcx_models import npcx_model, validate_swd_pins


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


class NpcxEC(PageFlash):
    device_name = command_prefix = "NPCX"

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

    def _check_size(self, size):
        if self.protocol is None or size != self.protocol.size:
            raise FlashError("NPCX image/range must match the complete detected flash capacity")

    def _check_protocol(self, protocol):
        if not isinstance(protocol, NpcxFlashProtocol) or protocol != self.protocol:
            raise FlashError("NPCX flash protocol changed")
        if not protocol.writable:
            raise FlashError("NPCX flash is write-protected; automatic unprotection is not provided")
