# SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
# SPDX-License-Identifier: GPL-2.0-or-later

"""Target family choices and their transport backends."""
from dataclasses import dataclass
from .geometry import FLASH_SIZES
from .ene_families import ene_family
from .ene_models import ENE_MODELS
from .npcx_models import NPCX_MODELS, npcx_model
from .mec_models import MEC_MODELS, INTEGRATED_FLASH_SIZE, MecSelection


@dataclass(frozen=True)
class Family:
    name: str
    read_protocol: bool = False
    transport: str = "ite"
    mec_selection: MecSelection | None = None

    @property
    def flash_sizes(self):
        if self.transport == "mec_jtag":
            return (256 * 1024,)
        if self.transport == "mec_swd" and self.name == "MEC1503":
            return range(4096, 256*1024*1024+1, 4096)
        if self.transport == "mec_swd":
            return (INTEGRATED_FLASH_SIZE,)
        if self.transport == "npcx_swd":
            return npcx_model(self.name).sizes
        return ene_family(self.name).sizes if self.transport == "ene_edi" else FLASH_SIZES

    @property
    def fixed_flash_size(self):
        sizes = self.flash_sizes
        return sizes[0] if len(sizes) == 1 else None

    @property
    def detected_flash_size(self):
        return self.transport == "npcx_swd" or (self.transport == "mec_swd" and self.name == "MEC1503")


FAMILIES = (
    Family("IT51xx", True),
    Family("IT55xx", True),
    Family("IT8xxx", True),
)

FAMILIES_BY_MANUFACTURER = {
    "ITE": FAMILIES,
    "ENE": tuple(Family(group.name, True, "ene_edi") for group in ENE_MODELS),
    "Microchip": tuple(sorted(
        [Family(model.name, True, "mec_swd", MecSelection("auto" if model.name == "MEC1503" else "dedicated"))
         for model in MEC_MODELS] + [Family("MEC1663", True, "mec_jtag")], key=lambda profile: profile.name)),
    "Nuvoton": tuple(Family(model.name, True, "npcx_swd")
                     for model in sorted(NPCX_MODELS, key=lambda model: model.name.casefold())),
}
