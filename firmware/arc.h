/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>
bool arc_open(unsigned tms, unsigned tck, unsigned tdi, unsigned tdo, int trst, uint32_t *id);
void arc_close(void);
void arc_set_deadline(unsigned milliseconds);
const char *arc_error(void);
bool arc_read(uint32_t address, bool aux, uint32_t *value);
bool arc_write(uint32_t address, bool aux, uint32_t value);
bool arc_halt(void);
bool arc_resume(void);
