# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared MEC flash simulator and image builder for host and GUI tests."""
import struct

from app.mec_image import ImageLayout
from app.mec_models import MEC_MODELS
from app.transport import TransportError

INTEGRATED_MODELS = tuple(m for m in MEC_MODELS if m.name != "MEC1503")


class MecBus:
    def __init__(self, model=INTEGRATED_MODELS[0], size=None):
        self.model = model
        self.size = size or 512*1024
        self.capacity = 512*1024
        self.offset = 0
        self.cs = 0
        self.jedec = 0x620613
        self.soc = model.device << 16 | (model.sub_ids[0] << 8 if model.sub_ids else 0) | 1
        self.memory = bytearray(b"\xff" * self.size)
        self.commands = []
        self.sr1 = self.sr2 = self.sr3 = 0
        self.caps = "CAPS MEC_SWD1"
        self.reply_override = None
        self.fault = ""
        self.closed = False

    def command(self, cmd):
        self.commands.append(cmd)
        words = cmd.split()
        if cmd == "CAPS":
            return self.caps
        if words[0] == "MECOPEN":
            if self.reply_override is not None:
                return self.reply_override
            return f"MECOPEN DPIDR=2BA01477 SOC={self.soc:08X} JEDEC={self.jedec:06X} CAPACITY={self.capacity} OFFSET={self.offset} SIZE={self.size} CS={self.cs} SR1={self.sr1:02X} SR2={self.sr2:02X} SR3={self.sr3:02X}"
        if cmd == "MECCHECK":
            return "MECCHECK OK"
        addr = int(words[1], 16)
        if words[0] == "MECERASE":
            if self.fault == "erase":
                raise TransportError("ERR MEC_FLASH_TIMEOUT")
            assert addr % 4096 == 0 and addr <= self.size-4096
            self.memory[addr:addr+4096] = b"\xff" * 4096
            return cmd + " OK"
        if words[0] == "MECWRITE":
            if self.fault == "write":
                raise TransportError("USB timeout")
            page = bytes.fromhex(words[2])
            assert len(page) == 256 and addr % 256 == 0 and addr <= self.size-256
            self.memory[addr:addr+256] = page
            return f"MECWRITE {addr:06X} OK"
        if words[0] == "MECREAD":
            page = bytes(self.memory[addr:addr+256])
            if self.fault == "verify" and addr == self.size-256:
                page = page[:-1] + bytes([page[-1] ^ 1])
            if self.fault == "address":
                addr += 256
            if self.fault == "short":
                page = page[:-1]
            return f"MECREAD {addr:06X} {page.hex().upper()}"
        raise AssertionError(cmd)

    def close(self):
        self.closed = True


DEFAULT_LAYOUT = ImageLayout(192, 0x38000)


def ec_image(version=b"OEM_TEST", layout=DEFAULT_LAYOUT, padded=None):
    image = bytearray(b"\xff"*(padded or layout.span))
    image[:160] = b"\x00"*160
    image[:5] = b"PHCM\x01"
    image[6] = 128 if layout.encrypted else 0
    struct.pack_into("<IIH", image, 8, 0xe0000, 0xe0101, layout.length//64)
    struct.pack_into("<I", image, 20, layout.payload)
    image[160:layout.payload] = b"\x5c"*(layout.payload-160)
    image[layout.payload:layout.end] = bytes((i % 251 for i in range(layout.end-layout.payload)))
    image[layout.payload+16:layout.payload+24] = version
    return bytes(image)
