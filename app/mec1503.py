# SPDX-License-Identifier: GPL-2.0-or-later
"""MEC1503 ROM-declared firmware images through Pico's SAF/SPI engine."""
from dataclasses import dataclass
import re
import zlib
from .mec import MecEC
from .mec_models import MecSelection
from .mec_image import ImageLayout, MAX_SPACE
from .npcx_models import validate_swd_pins
from .ec import FlashError
from .transport import TransportError


@dataclass(frozen=True)
class Mec1503Protocol:
    identity: tuple[int, int]
    capacity: int
    offsets: tuple[int, ...]
    backend: str
    layouts: tuple[ImageLayout, ...]
    writable: bool = True
    name: str = "Microchip MEC1503 firmware images"
    program_method: str = "mec_page"

    @property
    def size(self):
        return sum(layout.span for layout in self.layouts)


class Mec1503EC(MecEC):
    address_width = 8

    def __init__(self, bus, family="MEC1503", pins=(3, 2), selection=None):
        super().__init__(bus, family, pins, selection)
        if family != "MEC1503" or selection not in (None, MecSelection("auto")):
            raise ValueError("MEC1503 requires automatic EC image detection.")

    def enter_and_identify(self):
        self.identity = self.protocol = None
        validate_swd_pins(*self.pins)
        caps = self.bus.command("CAPS").split()
        if not caps or caps[0] != "CAPS" or "MEC1503_AUTO2" not in caps[1:]:
            raise TransportError("Install the matching Pico UF2 with MEC1503_AUTO2 support.")
        try:
            answer = self.bus.command(f"MEC3OPEN {self.pins[0]} {self.pins[1]}")
        except TransportError as exc:
            explanations = {
                "MEC_IMAGES_NOT_FOUND": "No valid Microchip PHCM v1 firmware image layout was found in the accessible flash boot tags. The EC region cannot be established automatically.",
                "MEC_LAYOUT_AMBIGUOUS": "More than one boot-tag layout was found. The EC flash device cannot be selected automatically.",
                "MEC_SAF_GEOMETRY": "The flash controller does not report a valid flash size and layout.",
                "MEC_SAF_ACCESS_DENIED": "The flash controller denied access to the EC images.",
                "MEC_MODEL_ID": "The detected chip identity does not match MEC1503.",
            }
            code = str(exc).split()
            message = explanations.get(code[1] if len(code) > 1 and code[0] == "ERR" else "")
            if message:
                raise FlashError(f"{message} ({exc})") from exc
            raise
        pattern = (r"MEC3OPEN DPIDR=([0-9A-F]{8}) SOC=([0-9A-F]{8}) CAPACITY=(\d+) COUNT=([12]) "
                   r"BASE0=([0-9A-F]{8}) SPAN0=(\d+) PAYLOAD0=(\d+) LENGTH0=(\d+) FLAGS0=([0-9A-F]{2}) "
                   r"BASE1=([0-9A-F]{8}) SPAN1=(\d+) PAYLOAD1=(\d+) LENGTH1=(\d+) FLAGS1=([0-9A-F]{2}) "
                   r"SIZE=(\d+) BACKEND=(SAF|SPI) WRITABLE=([01])")
        m = re.fullmatch(pattern, answer)
        if not m:
            raise TransportError(f"Invalid MEC1503 identity response: {answer}")
        dp, soc = (int(m[i], 16) for i in (1, 2))
        capacity, count = int(m[3]), int(m[4])
        offsets, layouts = [], []
        try:
            if (dp not in (0x2BA01477, 0x4BA00477) or soc & 0xFFFFFF00 != 0x00201400 or
                    soc & 255 == 255 or not 4096 <= capacity <= MAX_SPACE or capacity % 4096):
                raise ValueError("Invalid identity/capacity")
            for index in range(2):
                base = 5+index*5
                offset, span = int(m[base], 16), int(m[base+1])
                payload, length, flags = int(m[base+2]), int(m[base+3]), int(m[base+4], 16)
                if index >= count:
                    if any((offset, span, payload, length, flags)):
                        raise ValueError("Unexpected extra image")
                    continue
                layout = ImageLayout(payload, length, bool(flags & 128)).validate(capacity-offset)
                if offset < 256 or offset % 256 or span != layout.span:
                    raise ValueError("Invalid image address/size")
                offsets.append(offset)
                layouts.append(layout)
            ranges = sorted((o, o+l.end) for o, l in zip(offsets, layouts))
            if count == 2 and ranges[0][1] > ranges[1][0]:
                raise ValueError("Overlapping images")
            if int(m[15]) != sum(layout.span for layout in layouts):
                raise ValueError("Invalid total image size")
        except ValueError as exc:
            raise FlashError(f"MEC1503 identity or EC image locations are invalid: {exc}") from exc
        identity_data = f"{capacity}:{offsets}:{layouts}:{m[16]}".encode("ascii")
        self.identity = soc, zlib.crc32(identity_data)
        self.protocol = Mec1503Protocol(self.identity, capacity, tuple(offsets), m[16], tuple(layouts),
                                       writable=m[17] == "1")
        return self.identity

    def _check_protocol(self, protocol):
        if not isinstance(protocol, Mec1503Protocol) or protocol != self.protocol:
            raise FlashError("MEC1503 flash layout changed.")
        if not protocol.writable:
            raise FlashError("The flash controller does not provide erase/program access.")

    def _read_page(self, address):
        relative = address
        for layout in self.protocol.layouts:
            if relative < layout.span:
                if relative >= 160 and (relative+256 <= layout.payload or relative >= layout.end):
                    return b"\xff"*256
                break
            relative -= layout.span
        return super()._read_page(address)

    def erase_flash(self, size, protocol, progress=lambda done, total: None):
        self._check_size(size)
        self._check_protocol(protocol)
        base = 0
        for layout in protocol.layouts:
            for relative in range(0, layout.span, 4096):
                if relative < layout.end and relative+4096 > layout.payload:
                    command = f"MECERASE {base+relative:08X}"
                    if self.bus.command(command) != command + " OK":
                        raise TransportError(f"MEC erase was not acknowledged at 0x{base+relative:08X}")
                progress(base+relative+4096, size)
            base += layout.span
