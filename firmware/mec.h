/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "mec_image.h"
#define MEC_PAGE_SIZE 256u
#define MEC_SECTOR_SIZE 4096u
typedef struct {
    uint32_t dpidr, soc, jedec, capacity, offset, size;
    uint8_t sr1, sr2, sr3, cs;
    uint32_t bank[2];
    mec_image image[2];
    unsigned count;
    bool saf, writable;
} mec_identity;
bool mec_open_auto1503(unsigned dio, unsigned clk, mec_identity *id);
bool mec_open(const char *model, unsigned dio, unsigned clk, unsigned cs,
              uint32_t offset, uint32_t size, mec_identity *id);
bool mec_close(void);
bool mec_active(void);
bool mec_auto_active(void);
bool mec_check(void);
bool mec_read_page(uint32_t address, uint8_t *data);
bool mec_erase_sector(uint32_t address);
bool mec_write_page(uint32_t address, const uint8_t *data);
const char *mec_error(void);
bool mec_command(char *cmd);
void mec_tick(void);
