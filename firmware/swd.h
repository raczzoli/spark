/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>

/* ARM ADIv5 SW-DP / AHB-AP, APSEL=0. No automatic replay after faults. */
bool swd_open(unsigned data_pin, unsigned clock_pin, uint32_t *dpidr);
void swd_close(void);
bool swd_transfer(bool ap, bool read, unsigned reg, uint32_t *value);
bool swd_read32(uint32_t address, uint32_t *value);
bool swd_write32(uint32_t address, uint32_t value);
bool swd_read8(uint32_t address, uint8_t *value);
bool swd_write8(uint32_t address, uint8_t value);
const char *swd_error(void);
void swd_set_deadline(unsigned milliseconds);
