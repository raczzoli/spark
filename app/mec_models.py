# SPDX-License-Identifier: GPL-2.0-or-later
"""Documented MEC identities, not prefix-based compatibility guesses."""
from dataclasses import dataclass

JEDEC_SIZES = {0x620613: 512 * 1024, **{0xEF4000 + n: 1 << n for n in range(0x12, 0x19)}}
REGION_SIZES = range(4096, 16 * 1024 * 1024 + 1, 4096)


@dataclass(frozen=True)
class MecModel:
    name: str
    device: int
    sub_ids: tuple[int, ...] = ()
    cs_count: int = 2

    @property
    def legacy(self):
        return not self.sub_ids

    def accepts(self, soc, jedec, capacity):
        return (soc >> 16 == self.device and soc & 255 != 255 and
                ((soc >> 8 & 255) in self.sub_ids if self.sub_ids else soc >> 8 & 255 == 0) and
                JEDEC_SIZES.get(jedec) == capacity)


# Register/identity profiles retained for firmware regression tests and research.
# This is not the application support catalog: an ID does not define EC storage.
MEC_ENGINE_PROFILES = (
    MecModel("MEC1501", 0x20, (0x33, 0x34), 1),
    MecModel("MEC1503", 0x20, (0x14,), 1),
    MecModel("MEC1507", 0x20, (0x73, 0x74), 1),
    MecModel("MEC1515", 0x20, (0x15,), 1),
    MecModel("MEC1521", 0x23, (0x33, 0x34, 0x35), 2),
    MecModel("MEC1523", 0x23, (0x14, 0xB4), 2),
    MecModel("MEC1527", 0x23, (0x73, 0x74), 2),
    MecModel("MEC1547", 0x25, (0x54,), 2),
    MecModel("MEC1551", 0x2A, (0x44,), 2),
    MecModel("MEC1701", 0x2D, (), 1),
    MecModel("MEC1703", 0x2E, (), 1),
    MecModel("MEC1704", 0x33, (), 1),
    MecModel("MEC1705", 0x32, (), 1),
    MecModel("MEC1721", 0x22, (0x24, 0x27), 2),
    MecModel("MEC1723", 0x22, (0x34, 0x37, 0x44, 0x66), 2),
    MecModel("MEC1724", 0x22, (0x94, 0x97), 2),
    MecModel("MEC1725", 0x22, (0x57,), 2),
    MecModel("MEC1727", 0x22, (0x74, 0x77), 2),
    MecModel("MEC1728", 0x22, (0x94,), 2),
    MecModel("MEC1743", 0x26, (0x34,), 2),
    MecModel("MEC1753", 0x29, (0x34, 0x67), 2),
    MecModel("MEC1753B", 0x2C, (0x34, 0x67, 0x84, 0x87), 2),
    MecModel("MEC1757B", 0x2C, (0x77, 0xA4), 2),
    MecModel("MEC1759B", 0x2C, (0xD7,), 2),
)

# MEC1527/MEC1727 use integrated SST25PF040C. MEC1503 detects PHCM v1 image
# locations and lengths; an ID alone does not establish its flash layout.
INTEGRATED_FLASH_SIZE = 512 * 1024
INTEGRATED_FLASH_JEDEC = 0x620613
MEC_MODELS = tuple(model for model in MEC_ENGINE_PROFILES
                   if model.name in ("MEC1503", "MEC1527", "MEC1727"))


def mec_model(name):
    model = next((model for model in MEC_MODELS if model.name == name), None)
    if model is None:
        raise ValueError(f"{name} has no automatic EC flash profile.")
    return model


@dataclass(frozen=True)
class MecSelection:
    layout: str
    cs: int = 0
    offset: int = 0
    size: int = 0

    def validate(self, model):
        if self.cs not in range(model.cs_count):
            raise ValueError(f"{model.name} does not expose the selected QMSPI chip select.")
        if self.layout == "dedicated" and self.offset == self.size == 0:
            return
        if (self.layout == "region" and self.size in REGION_SIZES and
                self.offset >= 0 and self.offset % 4096 == 0 and
                self.offset + self.size <= 16 * 1024 * 1024):
            return
        raise ValueError("Select dedicated EC flash, or enter the known EC offset and size (multiples of 4 KiB) in shared flash.")
