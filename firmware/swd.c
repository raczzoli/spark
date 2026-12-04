/* SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
/* ARM ADIv5 wire format; see ARM CMSIS-DAP SWD protocol documentation.
 * Deliberately synchronous: USB never controls individual clock edges.
 * WAIT means a request was not accepted and is the only replayable reply.
 */
#include "swd.h"
#include "i2c_bus.h"
#include "hardware/gpio.h"

static unsigned dio, clk;
static bool opened;
static uint64_t command_deadline;
void swd_set_deadline(unsigned milliseconds) {
    command_deadline = milliseconds ? time_us_64() + (uint64_t)milliseconds * 1000 : 0;
}
static const char *error_text = "SWD_NOT_OPEN";
const char *swd_error(void) { return error_text; }
static bool fail(const char *text) { error_text = text; return false; }

static unsigned clock_bit(void) {
    gpio_put(clk, 0); busy_wait_us(1);
    gpio_put(clk, 1); busy_wait_us(1);
    unsigned value = gpio_get(dio);
    gpio_put(clk, 0);
    return value;
}
static void out(unsigned value, unsigned count) {
    for (unsigned i = 0; i < count; ++i) {
        gpio_put(dio, value & 1); clock_bit(); value >>= 1;
    }
}
static uint32_t in(unsigned count) {
    uint32_t value = 0;
    for (unsigned i = 0; i < count; ++i) value |= (uint32_t)clock_bit() << i;
    return value;
}
static unsigned parity(uint32_t value) {
    value ^= value >> 16; value ^= value >> 8; value ^= value >> 4;
    value ^= value >> 2; value ^= value >> 1;
    return value & 1;
}
static void host_turn(void) {
    clock_bit();
    gpio_put(dio, 0); gpio_set_dir(dio, GPIO_OUT);
}
bool swd_transfer(bool ap, bool read, unsigned reg, uint32_t *value) {
    if (!opened) return fail("SWD_NOT_OPEN");
    if (reg > 12 || (reg & 3)) return fail("SWD_REGISTER");
    unsigned bits = (unsigned)ap | ((unsigned)read << 1) | (reg & 12);
    unsigned request = 0x81 | (bits << 1) | (parity(bits) << 5);
    uint64_t deadline = time_us_64() + 20000;
    for (unsigned attempt = 0; attempt < 128; ++attempt) {
        if (command_deadline && time_us_64() >= command_deadline) return fail("SWD_COMMAND_TIMEOUT");
        out(request, 8);
        gpio_set_dir(dio, GPIO_IN); clock_bit();
        unsigned ack = in(3);
        if (ack == 1) {
            if (read) {
                uint32_t data = in(32);
                unsigned p = in(1);
                host_turn(); out(0, 8);
                if (parity(data) != p) return fail("SWD_PARITY");
                *value = data;
            } else {
                host_turn(); out(*value, 32); out(parity(*value), 1); out(0, 8);
            }
            return true;
        }
        if (ack != 2 && ack != 4) {
            /* Unknown ACK may have been a corrupted OK: release the data phase. */
            for (unsigned i = 0; i < 33; ++i) clock_bit();
        }
        host_turn(); out(0, 8);
        if (ack == 4) return fail("SWD_FAULT");
        if (ack != 2) return fail("SWD_NO_ACK");
        if (time_us_64() >= deadline) break;
    }
    return fail("SWD_WAIT_TIMEOUT");
}
static bool dp_write(unsigned reg, uint32_t value) { return swd_transfer(false, false, reg, &value); }
static bool ap_status(void) {
    uint32_t status;
    if (!swd_transfer(false, true, 4, &status)) return false;
    /* AHB bus failures / write-data parity can be reported after the AP ACK. */
    return (status & 0xb2) ? fail("SWD_AP_ERROR") : true;
}
static bool ap_write(unsigned reg, uint32_t value) {
    uint32_t flush;
    return swd_transfer(true, false, reg, &value) && swd_transfer(false, true, 12, &flush) && ap_status();
}
static bool ap_read(unsigned reg, uint32_t *value) {
    uint32_t posted, result;
    if (!swd_transfer(true, true, reg, &posted) || !swd_transfer(false, true, 12, &result) || !ap_status())
        return false;
    *value = result; return true;
}
void swd_close(void) {
    if (!opened) return;
    gpio_set_dir(dio, GPIO_IN); gpio_disable_pulls(dio);
    gpio_set_dir(clk, GPIO_IN); gpio_disable_pulls(clk);
    opened = false;
}
bool swd_open(unsigned data_pin, unsigned clock_pin, uint32_t *dpidr) {
    if (!valid_pin(data_pin) || !valid_pin(clock_pin) || data_pin == clock_pin)
        return fail("SWD_PINS");
    swd_close(); dio = data_pin; clk = clock_pin;
    gpio_init(dio); gpio_init(clk);
    gpio_disable_pulls(dio); gpio_disable_pulls(clk);
    gpio_put(clk, 0); gpio_put(dio, 1);
    gpio_set_dir(clk, GPIO_OUT); gpio_set_dir(dio, GPIO_OUT); opened = true;
    out(0xffffffff, 32); out(0xffffffff, 32);
    out(0xe79e, 16); /* JTAG-to-SWD select, LSB first. */
    out(0xffffffff, 32); out(0xffffffff, 32); out(0, 8);
    if (!swd_transfer(false, true, 0, dpidr)) goto failed;
    if (*dpidr != 0x2ba01477 && *dpidr != 0x4ba00477) {
        fail("SWD_DPIDR"); goto failed;
    }
    if (!dp_write(0, 0x1e) || !dp_write(8, 0) || !dp_write(4, 0x50000000)) goto failed;
    uint64_t deadline = time_us_64() + 500000;
    uint32_t status;
    do {
        if (!swd_transfer(false, true, 4, &status)) goto failed;
        if ((status & 0xa0000000) == 0xa0000000) break;
        if (time_us_64() >= deadline) { fail("SWD_POWER_TIMEOUT"); goto failed; }
    } while (true);
    uint32_t apid;
    if (!dp_write(8, 0xf0) || !ap_read(12, &apid) || !dp_write(8, 0)) goto failed;
    if ((apid & 0x0fff000f) != 0x04770001 || ((apid >> 13) & 15) != 8) {
        fail("SWD_AHB_AP"); goto failed;
    }
    return true;
failed:
    swd_close(); return false;
}
static bool address(uint32_t addr, bool byte) {
    if (!byte && (addr & 3)) return fail("SWD_ALIGNMENT");
    /* No TAR auto-increment: every access explicitly handles 1-KiB boundaries. */
    return ap_write(0, byte ? 0x23000000 : 0x23000002) && ap_write(4, addr);
}
bool swd_read32(uint32_t addr, uint32_t *value) { return address(addr, false) && ap_read(12, value); }
bool swd_write32(uint32_t addr, uint32_t value) { return address(addr, false) && ap_write(12, value); }
bool swd_read8(uint32_t addr, uint8_t *value) {
    uint32_t word;
    if (!address(addr, true) || !ap_read(12, &word)) return false;
    *value = (uint8_t)(word >> ((addr & 3) * 8)); return true;
}
bool swd_write8(uint32_t addr, uint8_t value) {
    return address(addr, true) && ap_write(12, (uint32_t)value << ((addr & 3) * 8));
}
