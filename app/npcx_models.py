# SPDX-License-Identifier: GPL-2.0-or-later
"""NPCX profiles with explicit Nuvoton/Zephyr identities; sources in docs/NPCX.md.

The requested laptop package has no published DEVICE_ID mapping. Its generation,
vendor and flash must be checked at runtime; no fixed capacity is inferred.
"""
from dataclasses import dataclass

JEDEC_SIZES = {0xEF4012: 256*1024, 0xEF4013: 512*1024, 0xEF4014: 1024*1024}


@dataclass(frozen=True)
class NpcxModel:
    name: str
    command: str
    generation: int
    device: int | None
    sizes: tuple[int, ...]
    cs: int = 1

    def accepts(self, soc, jedec, size):
        device = soc & 255
        return (soc >> 8 == (0x2000 | self.generation) and 0 < device < 255 and
                (self.device is None or device == self.device) and
                JEDEC_SIZES.get(jedec) == size and size in self.sizes)


NPCX_MODELS = (
    NpcxModel("NPCX997KAABX", "NPCX997KAABX", 9, None, tuple(JEDEC_SIZES.values())),
    NpcxModel("NPCX796FB / NPCX7M6FB", "NPCX7M6FB", 7, 0x21, (1024*1024,)),
    NpcxModel("NPCX796FC / NPCX7M6FC", "NPCX7M6FC", 7, 0x29, (512*1024,)),
    NpcxModel("NPCX797FC / NPCX7M7FC", "NPCX7M7FC", 7, 0x20, (512*1024,)),
    NpcxModel("NPCX993F / NPCX9M3F", "NPCX9M3F", 9, 0x25, (512*1024,)),
    NpcxModel("NPCX996F / NPCX9M6F", "NPCX9M6F", 9, 0x21, (512*1024,)),
    NpcxModel("NPCX9M7F", "NPCX9M7F", 9, 0x22, (1024*1024,)),
    NpcxModel("NPCX4M8F", "NPCX4M8F", 10, 0x23, (1024*1024,), 0),
)


def npcx_model(name):
    return next(model for model in NPCX_MODELS if model.name == name)


def validate_swd_pins(dio, clk):
    valid = lambda pin: isinstance(pin, int) and (0 <= pin <= 22 or 26 <= pin <= 28)
    if not valid(dio) or not valid(clk) or dio == clk:
        raise ValueError("SWDIO and SWCLK require distinct Pico GPIOs from 0-22 or 26-28.")
