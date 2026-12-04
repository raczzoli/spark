/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#define NPCX_PAGE_SIZE 256u
#define NPCX_SECTOR_SIZE 4096u
typedef struct {
    uint32_t dpidr, soc, jedec, size;
    uint8_t sr1, sr2;
} npcx_identity;
bool npcx_open(const char *model, unsigned dio, unsigned clk, npcx_identity *id);
bool npcx_close(void);
bool npcx_active(void);
bool npcx_read_page(uint32_t address, uint8_t *data);
bool npcx_erase_sector(uint32_t address);
bool npcx_write_page(uint32_t address, const uint8_t *data);
bool npcx_check(void);
const char *npcx_error(void);
bool npcx_command(char *cmd);
void npcx_tick(void);
