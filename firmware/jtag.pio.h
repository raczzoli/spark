/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Encoded from jtag.pio, following dbgr_open_drain.pio.h so building firmware
 * does not require a separate host C++ compiler for pioasm. The PIO test
 * decodes these words and checks them against the instruction source. */
#pragma once
#include "hardware/pio.h"

static const uint16_t mec_jtag_instructions[] = {
    0x80a0, /* pull block          side 0 */
    0x6020, /* out x, 32           side 0 */
    0x80a0, /* pull block          side 0 */
    0x6100, /* out pins, 32        side 0 [1] */
    0x5101, /* in pins, 1          side 1 [1] */
    0x0042, /* jmp x-- bitloop     side 0 */
    0x8020, /* push block          side 0 */
};

static const struct pio_program mec_jtag_program = {
    .instructions = mec_jtag_instructions,
    .length = 7,
    .origin = -1,
    .pio_version = 0
};

static inline pio_sm_config mec_jtag_program_get_default_config(uint offset) {
    pio_sm_config cfg = pio_get_default_sm_config();
    sm_config_set_wrap(&cfg, offset, offset + 6);
    sm_config_set_sideset(&cfg, 1, false, false);
    return cfg;
}
