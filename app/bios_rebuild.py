# SPDX-License-Identifier: GPL-2.0-or-later
"""File-only reconstruction; controller access is never performed here."""
from . import bios_microchip, bios_ccg, bios_ite


def can_rebuild(data, role):
    return (bios_microchip.can_rebuild(data, role) or
            role == 'USB-PD' and bool(bios_ccg.payload_profiles(data)) or
            role == 'EC' and bios_ite.can_rebuild(data))


def rebuild(component, base, role):
    if bios_microchip.can_rebuild(component, role):
        return {0: bios_microchip.rebuild_v0, 1: bios_microchip.rebuild_v1,
                3: bios_microchip.rebuild_v3}[component[4]](component, base)
    if role == 'USB-PD':
        return bios_ccg.rebuild(component, base)
    if role == 'EC':
        return bios_ite.rebuild(component, base)
    raise ValueError('This component has no supported reconstruction layout.')
