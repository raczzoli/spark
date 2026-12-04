/* SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
 * SPDX-FileCopyrightText: 2020 Nuvoton Technology Corporation
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
/* FIU/UMA sequences adapted from OpenOCD contrib/loaders/flash/npcx.
 * Executed through AHB-AP instead of a target RAM loader: no RAM overwrite.
 * Unlike the reference loader, never clears flash protection/status registers.
 * Model IDs/capacities: Nuvoton's Zephyr DTS and Chromium EC definitions.
 * NPCX997KAABX uses the NPCX9 CS1 path, with runtime vendor/generation/JEDEC
 * checks. Its package-specific DEVICE_ID is not published; see README.md.
 */
#include <string.h>
#include "npcx.h"
#include "swd.h"
#include "pico/stdlib.h"

#define DHCSR 0xe000edf0u
#define CPUID 0xe000ed00u
#define MSWC 0x400c1000u
#define DEVALT0 0x400c3010u
#define FREEZE3 0x400c3078u
#define FIU 0x40020000u
#define CODE (FIU + 0x16)
#define DB0 (FIU + 0x1a)
#define CTS (FIU + 0x1e)
#define ECTS (FIU + 0x1f)
#define HALTED (1u << 17)
#define RESET_SEEN (1u << 25)

typedef struct { const char *name; uint8_t generation, device, cs; uint32_t size; } profile;
static const profile profiles[] = {
    {"NPCX997KAABX", 9, 0,    1, 0},
    {"NPCX7M6FB",    7, 0x21, 1, 1024*1024},
    {"NPCX7M6FC",    7, 0x29, 1, 512*1024},
    {"NPCX7M7FC",    7, 0x20, 1, 512*1024},
    {"NPCX9M3F",     9, 0x25, 1, 512*1024},
    {"NPCX9M6F",     9, 0x21, 1, 512*1024},
    {"NPCX9M7F",     9, 0x22, 1, 1024*1024},
    {"NPCX4M8F",    10, 0x23, 0, 1024*1024},
};
static const profile *selected;
static npcx_identity identity;
static bool active, halted_by_us, core_saved, regs_saved, faulted, flash_modified;
static uint32_t saved_dhcsr;
static uint8_t saved_mux, saved_freeze, saved_ects;
static uint64_t touched;
static const char *error_text;
const char *npcx_error(void) { return error_text ? error_text : swd_error(); }
static bool fail(const char *text) { error_text = text; return false; }
bool npcx_active(void) { return active; }

static bool chip_id(uint32_t *soc) {
    uint8_t vendor, generation, device;
    if (!swd_read8(MSWC+0x20, &vendor) || !swd_read8(MSWC+0x1c, &generation) ||
        !swd_read8(MSWC+0x22, &device)) return false;
    *soc = ((uint32_t)vendor << 16) | ((uint32_t)generation << 8) | device;
    return true;
}
static bool cs(bool high) {
    uint8_t value;
    if (!swd_read8(ECTS, &value)) return false;
    if (value & 8) return fail("NPCX_FIU_LOCKED");
    /* Keep the other device deselected; only the selected internal CS changes. */
    value |= 3;
    if (!high) value &= (uint8_t)~(1u << selected->cs);
    return swd_write8(ECTS, value);
}
static bool execute(uint8_t code, uint8_t flags) {
    uint8_t value;
    if (!swd_write8(CODE, code) ||
        !swd_write8(CTS, 0x80 | (selected->cs << 6) | flags)) return false;
    uint64_t deadline = time_us_64() + 100000;
    do {
        if (!swd_read8(CTS, &value)) return false;
        if (!(value & 0x80)) return true;
    } while (time_us_64() < deadline);
    return fail("NPCX_UMA_TIMEOUT");
}
static bool finish_transaction(bool okay) {
    const char *cause = okay ? NULL : npcx_error();
    bool released = cs(true);
    if (!okay) error_text = cause;
    return okay && released;
}
static bool flash_read_command(uint8_t opcode, uint8_t *data, unsigned count) {
    if (!cs(false)) return false;
    bool okay = execute(opcode, 0);
    for (unsigned i=0; okay && i<count; ++i)
        okay = execute(0, 0x11) && swd_read8(DB0, &data[i]);
    return finish_transaction(okay);
}
static bool flash_id(uint32_t *jedec) {
    uint8_t bytes[3];
    if (!flash_read_command(0x9f, bytes, 3)) return false;
    *jedec = ((uint32_t)bytes[0] << 16) | ((uint32_t)bytes[1] << 8) | bytes[2];
    return true;
}
static bool status(void) {
    return flash_read_command(0x05, &identity.sr1, 1) &&
           flash_read_command(0x35, &identity.sr2, 1);
}
static bool ready(unsigned milliseconds) {
    uint64_t deadline = time_us_64() + (uint64_t)milliseconds * 1000;
    do {
        if (!flash_read_command(0x05, &identity.sr1, 1)) return false;
        if (!(identity.sr1 & 1)) return true;
        sleep_us(100);
    } while (time_us_64() < deadline);
    return fail("NPCX_FLASH_TIMEOUT");
}
static bool state(void) {
    uint32_t core, soc;
    if (!active || faulted) return fail("NPCX_SESSION_INACTIVE");
    if (!swd_read32(DHCSR, &core) || !chip_id(&soc)) return false;
    if (!(core & HALTED) || (core & RESET_SEEN)) return fail("NPCX_SESSION_LOST");
    if (soc != identity.soc) return fail("NPCX_ID_CHANGED");
    touched = time_us_64(); return true;
}
static bool bounds(uint32_t addr, uint32_t length) {
    if (addr % length || length > identity.size || addr > identity.size - length)
        return fail("NPCX_RANGE");
    return true;
}
static bool finish_operation(bool okay) {
    if (!okay) faulted = true;
    return okay;
}
bool npcx_check(void) {
    error_text = NULL;
    uint32_t jedec;
    bool okay = state() && flash_id(&jedec);
    if (okay && jedec != identity.jedec) okay = fail("NPCX_FLASH_CHANGED");
    return finish_operation(okay);
}
static bool writable(void) {
    if (!npcx_check() || !status()) return false;
    if ((identity.sr1 & 0x1c) || (identity.sr2 & 0x40)) return fail("NPCX_FLASH_PROTECTED");
    if ((identity.sr1 & 1) || (identity.sr2 & 0x80)) return fail("NPCX_FLASH_BUSY");
    if (!cs(false)) return false;
    if (!finish_transaction(execute(0x06, 0)) || !ready(100)) return false;
    return (identity.sr1 & 2) ? true : fail("NPCX_WRITE_ENABLE");
}
static bool send_address(uint32_t address) {
    for (int shift=16; shift>=0; shift-=8)
        if (!execute((uint8_t)(address >> shift), 0x20)) return false;
    return true;
}
bool npcx_read_page(uint32_t addr, uint8_t *data) {
    error_text = NULL;
    if (!bounds(addr, NPCX_PAGE_SIZE) || !state()) return finish_operation(false);
    if (!cs(false)) return finish_operation(false);
    bool okay = execute(0x03, 0) && send_address(addr);
    for (unsigned i=0; okay && i<NPCX_PAGE_SIZE; ++i)
        okay = execute(0, 0x11) && swd_read8(DB0, &data[i]);
    return finish_operation(finish_transaction(okay) && state());
}
bool npcx_erase_sector(uint32_t addr) {
    error_text = NULL;
    if (!bounds(addr, NPCX_SECTOR_SIZE) || !writable()) return finish_operation(false);
    if (!cs(false)) return finish_operation(false);
    flash_modified = true;
    bool okay = execute(0x20, 0) && send_address(addr);
    return finish_operation(finish_transaction(okay) && ready(5000) && state());
}
bool npcx_write_page(uint32_t addr, const uint8_t *data) {
    error_text = NULL;
    if (!bounds(addr, NPCX_PAGE_SIZE) || !writable()) return finish_operation(false);
    if (!cs(false)) return finish_operation(false);
    flash_modified = true;
    bool okay = execute(0x02, 0) && send_address(addr);
    for (unsigned i=0; okay && i<NPCX_PAGE_SIZE; ++i) okay = execute(data[i], 0x20);
    return finish_operation(finish_transaction(okay) && ready(1000) && state());
}
bool npcx_close(void) {
    if (!selected && !active && !core_saved) return true;
    bool okay = true;
    /* A timed-out operation still gets a bounded cleanup attempt. */
    if (regs_saved || core_saved) swd_set_deadline(1000);
    if (regs_saved) {
        okay = cs(true);
        /* Disarm WEL after a partially sent operation; never change SR/BP/OTP. */
        if (okay && cs(false)) okay = finish_transaction(execute(0x04, 0));
        else okay = false;
        bool restored = swd_write8(ECTS, saved_ects) && swd_write8(DEVALT0, saved_mux) &&
                        swd_write8(FREEZE3, saved_freeze);
        okay = okay && restored;
    }
    if (core_saved) {
        uint32_t control = saved_dhcsr & 0xf;
        if (halted_by_us) control &= ~2u;
        /* A disconnected host may have left only part of the image written.
         * Modified flash needs a target power cycle, including on idle expiry. */
        if (!okay || faulted || flash_modified) control = 3;
        bool restored = swd_write32(DHCSR, 0xa05f0000 | control);
        okay = okay && restored;
    }
    swd_close();
    if (regs_saved || core_saved) swd_set_deadline(0);
    active = core_saved = halted_by_us = regs_saved = faulted = flash_modified = false;
    selected = NULL;
    return okay;
}
bool npcx_open(const char *model, unsigned dio, unsigned clk, npcx_identity *out) {
    error_text = NULL;
    memset(out, 0, sizeof *out);
    if (active) return fail("NPCX_ALREADY_OPEN");
    selected = NULL;
    for (unsigned i=0; i<sizeof profiles/sizeof profiles[0]; ++i)
        if (!strcmp(model, profiles[i].name)) selected = &profiles[i];
    if (!selected) return fail("NPCX_MODEL");
    memset(&identity, 0, sizeof identity);
    if (!swd_open(dio, clk, &identity.dpidr)) { *out = identity; return false; }
    uint32_t cpu;
    if (!swd_read32(CPUID, &cpu) || !chip_id(&identity.soc)) goto failed;
    if ((cpu & 0xff0ffff0) != 0x410fc240) { fail("NPCX_CPU"); goto failed; }
    uint8_t device = identity.soc & 255;
    if ((identity.soc >> 8) != (0x2000u | selected->generation) || !device || device == 255 ||
        (selected->device && device != selected->device)) { fail("NPCX_MODEL_ID"); goto failed; }
    /* No undocumented package->DEVICE_ID guess for NPCX997KAABX. Device IDs
     * alone do not prove an OEM package suffix; display the raw identity. */
    if (!swd_read32(DHCSR, &saved_dhcsr)) goto failed;
    core_saved = true; halted_by_us = !(saved_dhcsr & HALTED);
    if (!swd_write32(DHCSR, 0xa05f0003)) goto failed;
    uint64_t deadline = time_us_64() + 500000;
    do {
        if (!swd_read32(DHCSR, &cpu)) goto failed;
        if (cpu & HALTED) break;
        if (time_us_64() >= deadline) { fail("NPCX_HALT_TIMEOUT"); goto failed; }
    } while (true);
    if (!swd_read8(DEVALT0, &saved_mux) || !swd_read8(FREEZE3, &saved_freeze) ||
        !swd_read8(ECTS, &saved_ects)) goto failed;
    if (saved_ects & 8) { fail("NPCX_FIU_LOCKED"); goto failed; }
    if ((saved_ects & 3) != 3) { fail("NPCX_FIU_BUSY"); goto failed; }
    regs_saved = true;
    uint8_t mux_check, freeze_check;
    if (!swd_write8(FREEZE3, saved_freeze & 0x7f) ||
        !swd_write8(DEVALT0, saved_mux | 0x80) ||
        !swd_read8(FREEZE3, &freeze_check) || !swd_read8(DEVALT0, &mux_check)) goto failed;
    if ((freeze_check & 0x80) || !(mux_check & 0x80)) { fail("NPCX_CONFIG"); goto failed; }
    if (!flash_id(&identity.jedec)) goto failed;
    /* Exactly the JEDEC IDs covered by the upstream driver; no guessed size. */
    switch (identity.jedec) {
        case 0xef4012: identity.size = 256*1024; break;
        case 0xef4013: identity.size = 512*1024; break;
        case 0xef4014: identity.size = 1024*1024; break;
        default: fail("NPCX_FLASH_ID"); goto failed;
    }
    if (selected->size && identity.size != selected->size) { fail("NPCX_FLASH_SIZE"); goto failed; }
    if (!status()) goto failed;
    if ((identity.sr1 & 1) || (identity.sr2 & 0x80)) { fail("NPCX_FLASH_BUSY"); goto failed; }
    active = true;
    if (!state()) goto failed;
    *out = identity; return true;
failed:;
    const char *cause = npcx_error();
    *out = identity;
    (void)npcx_close(); error_text = cause;
    return false;
}
void npcx_tick(void) {
    /* A crashed/disconnected host cannot leave the bus driven indefinitely. */
    if (active && time_us_64() - touched > 30000000) (void)npcx_close();
}
