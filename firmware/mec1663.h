/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#define MEC1663_SIZE 262144u
#define MEC1663_PAGE 256u
#define MEC1663_SECTOR 2048u
typedef struct { uint32_t tap, soc, status; bool writable; } mec1663_identity;
bool mec1663_open(unsigned tms, unsigned tck, unsigned tdi, unsigned tdo, int trst, mec1663_identity *id);
bool mec1663_close(void);
bool mec1663_active(void);
bool mec1663_check(void);
void mec1663_tick(void);
const char *mec1663_error(void);
bool mec1663_read(uint32_t address, uint8_t *data);
bool mec1663_erase(uint32_t address);
bool mec1663_write(uint32_t address, const uint8_t *data);
bool mec1663_command(char *cmd);
