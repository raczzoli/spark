# SPDX-License-Identifier: GPL-2.0-or-later
"""Controller model profiles and documented firmware storage.

Profiles describe memory geometry without restricting compatible silicon IDs.
Protocol references and accessible memory regions are recorded in docs/PD.md.
External SPI capacity is always selected manually.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class PDModel:
    name: str
    external_spi: bool
    # Fixed internal flash capacity, when documented for the exact model.
    capacity: int | None = None
    protocol: str = "ti4cc"
    row_size: int = 0
    nvm_power: int = 0x80

    def valid_capacity(self, size):
        return valid_capacity(size) if self.external_spi else size == self.capacity and size is not None


MODELS = (
    PDModel("TPS65987S", external_spi=True),
    PDModel("TPS65987D (DH)", external_spi=True),
    PDModel("TPS65988 (DH)", external_spi=True),
    PDModel("TPS65981", external_spi=True),
    PDModel("TPS65982", external_spi=True),
    PDModel("TPS65986", external_spi=True),
    PDModel("TPS65987DDK", external_spi=True),
    PDModel("TPS65988DK", external_spi=True),
    PDModel("TPS65983B", external_spi=True),
    PDModel("CYPD3125-40LQXI", False, 128 * 1024, "ccg_hpi", 128),
    PDModel("CYPD4125-40LQXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD4126-40LQXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD4225-40LQXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD4226-40LQXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD4236-40LQXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD5125-40LQXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD5126-40LQXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD5225-96BZXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD5235-96BZXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD5236-96BZXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD6125-40LQXI", False, 128 * 1024, "ccg_hpi", 256),
    PDModel("CYPD6227-96BZXI", False, 64 * 1024, "ccg_hpi", 128),
    PDModel("STUSB4500", False, 40, "st_nvm"),
    PDModel("STUSB4700", False, 40, "st_nvm", nvm_power=0),
    PDModel("STUSB4710", False, 40, "st_nvm", nvm_power=0),
)

# Default host addresses, followed by discovery of firmware-overridden addresses.
HOST_ADDRESSES = (0x38, 0x3F, *range(0x20, 0x28))

# Suggested external SPI capacities, never model-specific defaults.
FLASH_CAPACITIES = tuple(64 * 1024 * 2**power for power in range(9))


def valid_capacity(size):
    return isinstance(size, int) and 0 < size <= 2**32 and size % 4096 == 0
