# SPDX-License-Identifier: GPL-2.0-or-later
"""Plain I2C register transport for PD interfaces without TI block framing."""
from .ec_transport import ECTransport
from .pd import PDError
from .transport import TransportError


class PDRegisterTransport(ECTransport):
    def __init__(self, port, pins=(3, 2), address=None, timeout=3):
        if pins[0] == pins[1] or any(p not in (*range(23), 26, 27, 28) for p in pins):
            raise ValueError("Select two different Pico GPIOs")
        if address is not None and not 8 <= address <= 0x77:
            raise ValueError("Invalid 7-bit I2C address")
        self.address = address
        super().__init__(port, timeout)
        try:
            self.capabilities()
            self.command("ENDSESSION" if self.supports("SESSION") else "RELEASE")
            self.pins(*pins)
            self.command("I2CTIMING 5")
        except Exception:
            self.close()
            raise

    def read_register(self, register, count, width=1):
        self.write(self.address, register.to_bytes(width, "little"))
        return self.read(self.address, count)

    def write_register(self, register, data, width=1):
        self.write(self.address, register.to_bytes(width, "little") + bytes(data))


def discover(bus, addresses, identify):
    """Only read identity registers during address discovery; never flash tasks."""
    if bus.address is not None:
        return identify()
    for address in dict.fromkeys(addresses):
        bus.address = address
        try:
            return identify()
        except TransportError as exc:
            if not bus._synchronized or str(exc) not in ("ERR ADDRESS_NACK", "ERR DATA_NACK"):
                raise
        except PDError:
            pass
    raise PDError("No matching PD host interface found. Check SDA, SCL, common ground and target power.")
