/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>
bool jtag_io_open(unsigned tms, unsigned tck, unsigned tdi, unsigned tdo, int trst);
void jtag_io_close(void);
/* One bit per TCK, LSB first. No additional clocks are generated. */
bool jtag_io_clock(unsigned count, uint32_t tms, uint32_t tdi, uint32_t *tdo);
