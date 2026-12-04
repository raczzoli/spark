# SPDX-License-Identifier: GPL-2.0-or-later
"""MEC1663 integrated 256 KiB flash over the Pico ARC/JTAG engine."""
import re
from dataclasses import dataclass
from .ec import FlashError
from .mec import MecEC
from .transport import TransportError

FLASH_SIZE = 256 * 1024
DEFAULT_PINS = (3, 2, 4, 5, -1)  # TMS, TCK, TDI, TDO, optional nTRST


def validate_jtag_pins(tms, tck, tdi, tdo, trst=-1):
    pins = (tms, tck, tdi, tdo) + (() if trst == -1 else (trst,))
    if (len(set(pins)) != len(pins) or
            any(type(pin) is not int or not (0 <= pin <= 22 or 26 <= pin <= 28) for pin in pins)):
        raise ValueError("JTAG requires distinct GPIOs from 0-22 or 26-28; nTRST may be None.")


@dataclass(frozen=True)
class Mec1663Protocol:
    identity: tuple[int, int]
    status: int = 0
    size: int = FLASH_SIZE
    name: str = "Microchip MEC1663 internal flash through JTAG"
    program_method: str = "mec1663_page"

    @property
    def writable(self):
        return not self.status & 0x68


class Mec1663EC(MecEC):
    command_prefix = "MEC16"
    sector_size = 2048

    def __init__(self, bus, family="MEC1663", pins=DEFAULT_PINS):
        if family != "MEC1663":
            raise ValueError("Unknown ARC/JTAG EC model")
        self.bus, self.pins = bus, pins
        self.identity = self.protocol = None

    def enter_and_identify(self):
        self.identity = self.protocol = None
        validate_jtag_pins(*self.pins)
        caps = self.bus.command("CAPS").split()
        if not caps or caps[0] != "CAPS" or "MEC1663_JTAG1" not in caps[1:]:
            raise TransportError("Install the matching Pico UF2 with MEC1663_JTAG1 support.")
        pins = self.pins if len(self.pins) == 5 else (*self.pins, -1)
        answer = self.bus.command("MEC16OPEN " + " ".join(map(str, pins)))
        match = re.fullmatch(r"MEC16OPEN TAP=([0-9A-F]{8}) SOC=([0-9A-F]{4}) SIZE=(\d+) STATUS=([0-9A-F]{8}) WRITABLE=([01])", answer)
        if not match:
            raise TransportError(f"Invalid MEC1663 identity response: {answer}")
        tap, soc, size, status, writable = (int(match[i], base) for i, base in ((1,16),(2,16),(3,10),(4,16),(5,10)))
        if (((tap >> 1) & 0x7ff) != 0x258 or ((tap >> 12) & 63) != 2 or not tap & 1 or
                soc & 255 in (0,255) or soc >> 8 == 255 or size != FLASH_SIZE):
            raise FlashError("MEC1663 ARC identity or flash geometry does not match the selected profile")
        if status & 0x761:
            raise FlashError("MEC1663 flash is busy, inaccessible or reports a controller error")
        protocol = Mec1663Protocol((soc, tap), status)
        if bool(writable) != protocol.writable:
            raise FlashError("Inconsistent MEC1663 flash protection status")
        self.identity, self.protocol = protocol.identity, protocol
        return self.identity

    def _check_protocol(self, protocol):
        if not isinstance(protocol, Mec1663Protocol) or protocol != self.protocol:
            raise FlashError("MEC1663 flash protocol changed")
        if not protocol.writable:
            raise FlashError("MEC1663 flash is write-protected")
