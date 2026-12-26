# SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
# SPDX-License-Identifier: GPL-2.0-or-later

"""EC command adapter on the shared Pico USB connection."""
import re
import time
import serial
from .transport import PicoTransport, TransportError
from .geometry import MAX_FLASH_SIZE, PAGE_SIZE


class ECTransport(PicoTransport):
    COMMAND_TIMEOUTS = {
        "AAI64": 25, "AAI256": 25, "AAIV2_64": 25,
        "AAIV2_256": 25, "PAGE64": 25, "ERASESECTOR": 25,
        "ENTERDBGR": 8, "WAVESWEEP": 8, "WAVEPOWER": 50,
        "ENEOPEN": 15,
        "MEC16OPEN": 35, "MEC16CHECK": 35, "MEC16READ": 35,
        "MEC16ERASE": 35, "MEC16WRITE": 35, "MEC16CLOSE": 5,
        "MECOPEN": 35, "MEC3OPEN": 35, "MECREAD": 35, "MECWRITE": 95,
        "MECERASE": 95, "MECCHECK": 35, "MECCLOSE": 5,
        "NPCXOPEN": 20, "NPCXREAD": 20, "NPCXWRITE": 20,
        "NPCXERASE": 20, "NPCXCHECK": 5, "NPCXCLOSE": 5,
    }

    def __init__(self, port, timeout=2):
        super().__init__(port, timeout)
        self._fast_aai = None
        self._fast_aai256 = False
        self._fast_aai_v2 = False
        self._fast_aai_v2_256 = False
        self._fast_page = False

    @classmethod
    def wait_power_cycle(cls, port, pins, status=lambda message: None):
        """Arm the Pico before target power is removed and restored."""
        with cls(port, timeout=5) as bus:
            bus.pins(*pins)
        with serial.Serial(port, 115200, timeout=1, write_timeout=2) as link:
            time.sleep(0.25)
            link.reset_input_buffer()
            link.write(b"WAVEPOWER\n")
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                raw = link.readline()
                if not raw:
                    continue
                answer = raw.decode("ascii", errors="replace").strip()
                if answer == "READY WAVEPOWER WAIT_POWER_OFF":
                    status("Pico is armed: disconnect the laptop's internal power pack if connected, unplug external power for 5 seconds, then reconnect external power.")
                elif answer == "POWER_OFF_DETECTED WAIT_POWER_ON":
                    status("Power off detected: reconnect laptop power now.")
                elif answer.startswith("WAVEPOWER "):
                    if not re.fullmatch(r"WAVEPOWER \d+ ADDRESS_ACK", answer):
                        status(f"Power-on waveform did not ACK ({answer}); trying direct entry now.")
                        return False
                    status("Power cycle captured; entering EC debug mode.")
                    return True
                elif answer.startswith("ERR WAVEPOWER_"):
                    raise TransportError(answer)
            raise TransportError("Timed out waiting for the laptop power cycle")

    def close(self):
        if self.port.is_open:
            try:
                # A timed-out flash command may still be executing. Do not
                # queue another target command behind it or consume its reply.
                if self._synchronized and self.command("RELEASE") != "OK":
                    raise TransportError("Invalid RELEASE acknowledgement")
            finally:
                super().close()

    def reg_read(self, reg):
        answer = self.command(f"REGREAD {reg:02X}")
        match = re.fullmatch(r"REG ([0-9A-F]{2}) ([0-9A-F]{2})", answer)
        if not match or int(match[1],16) != reg:
            raise TransportError(f"Invalid register response: {answer}")
        return int(match[2],16)

    def reg_write(self, reg, value):
        if self.command(f"REGWRITE {reg:02X} {value:02X}") != "OK":
            raise TransportError("Register write not acknowledged")

    def spi_status(self):
        answer = self.command("SPISTATUS")
        if not re.fullmatch(r"STATUS [0-9A-F]{2}", answer):
            raise TransportError(f"Invalid flash status: {answer}")
        return int(answer[7:],16)

    def flash_id(self, port):
        answer = self.command(f"FLASHID {port:02X}")
        if not re.fullmatch(r"FLASHID [0-9A-F]{6}", answer):
            raise TransportError(f"Invalid flash ID response: {answer}")
        return bytes.fromhex(answer[8:])

    def session(self):
        answer = self.command("SESSION")
        match = re.fullmatch(r"SESSION CHIPID=([0-9A-F]{4,6}) CHIPVER=([0-9A-F]{2})", answer)
        if not match:
            raise TransportError(f"Invalid session response: {answer}")
        return int(match[1],16), int(match[2],16)

    def select_ite_family(self, family):
        if family not in ("IT51xx", "IT55xx", "IT8xxx"):
            raise ValueError("Unknown ITE family")
        if self.command(f"ITEFAMILY {family.upper()}") != "OK":
            raise TransportError("ITE family configuration failed")

    def erase_sector(self, address, opcode):
        if self.command(f"ERASESECTOR {address:06X} {opcode:02X}") != f"ERASESECTOR {address:06X} OK":
            raise TransportError("Sector erase not acknowledged")

    def pins(self, sda, scl):
        if self.command(f"PINS {sda} {scl}") != "OK":
            raise TransportError("Pin configuration failed")

    def wave(self):
        answer = self.command("WAVESWEEP")
        if not answer.startswith("SWEEP ") or not re.search(r"\b\d+:ACK\b", answer):
            raise TransportError(f"DBGR entry sequence failed: {answer}")

    def enter_dbgr(self):
        answer = self.command("ENTERDBGR")
        match = re.fullmatch(
            r"ENTERDBGR RATE=\d+ CHIPID=([0-9A-F]{4,6}) CHIPVER=([0-9A-F]{2}) WDT=[0-9A-F]{2}",
            answer,
        )
        if not match:
            raise TransportError(f"DBGR identification failed: {answer}")
        return int(match[1], 16), int(match[2], 16)

    def read_page(self, address):
        if address < 0 or address > MAX_FLASH_SIZE - PAGE_SIZE or address % PAGE_SIZE:
            raise ValueError("READPAGE requires an aligned page within the supported flash range")
        answer = self.command(f"READPAGE {address:06X}")
        match = re.fullmatch(r"PAGE ([0-9A-F]{6}) ([0-9A-F]{512})", answer)
        if not match or int(match[1], 16) != address:
            raise TransportError(f"Invalid flash page response at 0x{address:06X}: {answer[:80]}")
        return bytes.fromhex(match[2])

    def fast_aai_available(self):
        if self._fast_aai is None:
            caps = self.capabilities()
            self._fast_aai = "AAI64" in caps
            self._fast_aai256 = "AAI256" in caps
            self._fast_aai_v2 = "AAIV2_64" in caps
            self._fast_aai_v2_256 = "AAIV2_256" in caps
            self._fast_page = "PAGE64" in caps
        return self._fast_aai

    def fast_aai256_available(self):
        self.fast_aai_available()
        return self._fast_aai256

    def fast_aai_v2_available(self):
        self.fast_aai_available()
        return self._fast_aai_v2

    def fast_aai_v2_256_available(self):
        self.fast_aai_available()
        return self._fast_aai_v2_256

    def fast_page_available(self):
        self.fast_aai_available()
        return self._fast_page

    def program_v2_64(self, address, data, page_program=False):
        name = "PAGE64" if page_program else "AAIV2_64"
        self._program_block(name, address, data, 64)

    def program_v2_256(self, address, data):
        self._program_block("AAIV2_256", address, data, 256)

    def program256(self, address, data):
        self._program_block("AAI256", address, data, 256)

    def program64(self, address, data):
        self._program_block("AAI64", address, data, 64)

    def _program_block(self, name, address, data, count):
        if (address < 0 or address > MAX_FLASH_SIZE - count or
                address % count or len(data) != count):
            raise ValueError(f"{name} requires an aligned {count}-byte block within 1 MiB")
        answer = self.command(f"{name} {address:06X} {bytes(data).hex().upper()}")
        if answer != f"{name} {address:06X} OK":
            raise TransportError(f"Unexpected {name} response: {answer}")

    def write(self, address, data):
        if not data or len(data) > 64:
            raise ValueError("I2C transfer must contain 1–64 bytes")
        if self.command(f"WRITE {address:02X} {bytes(data).hex().upper()}") != "OK":
            raise TransportError("I2C register write failed")

    def read(self, address, count):
        if not 1 <= count <= 64:
            raise ValueError("I2C read must request 1–64 bytes")
        response = self.command(f"READ {address:02X} {count}")
        if not re.fullmatch(r"DATA [0-9A-F]+", response):
            raise TransportError(f"Invalid USB response: {response}")
        data = bytes.fromhex(response[5:])
        if len(data) != count:
            raise TransportError("I2C response length does not match the request")
        return data
