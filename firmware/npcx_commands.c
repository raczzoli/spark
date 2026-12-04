/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <stdio.h>
#include <string.h>
#include "npcx.h"
#include "command_parse.h"
#include "usb_output.h"
#include "i2c_bus.h"
#include "device_runtime.h"
#include "ec_commands.h"
#include "swd.h"

bool npcx_command(char *cmd) {
    if (strncmp(cmd, "NPCX", 4)) return false;
    if (!strcmp(cmd, "NPCXCLOSE")) {
        usb_puts(npcx_close() ? "OK" : "ERR NPCX_CLOSE"); return true;
    }
    if (!strcmp(cmd, "NPCXCHECK")) {
        if (npcx_check()) usb_puts("NPCXCHECK OK");
        else usb_printf("ERR %s\n", npcx_error());
        return true;
    }
    int used = 0;
    unsigned dio, clk, addr;
    char model[24];
    if (!strncmp(cmd, "NPCXOPEN ", 9)) {
        if (sscanf(cmd, "NPCXOPEN %23s %2u %2u%n", model, &dio, &clk, &used) != 3 ||
            cmd[used] || !valid_pin(dio) || !valid_pin(clk) || dio == clk) {
            usb_puts("ERR NPCX_ARGUMENT"); return true;
        }
        if (!device_end_session()) { usb_puts("ERR EC_CLOSE"); return true; }
        release_bus();
        /* Closing a previous SWD session consumes its own cleanup budget. */
        swd_set_deadline(ec_command_budget(cmd));
        npcx_identity id;
        if (!npcx_open(model, dio, clk, &id)) {
            usb_printf("ERR %s DPIDR=%08lX SOC=%06lX JEDEC=%06lX\n", npcx_error(),
                       (unsigned long)id.dpidr, (unsigned long)id.soc, (unsigned long)id.jedec);
            return true;
        }
        usb_printf("NPCXOPEN DPIDR=%08lX SOC=%06lX JEDEC=%06lX SIZE=%lu SR1=%02X SR2=%02X\n",
                   (unsigned long)id.dpidr, (unsigned long)id.soc, (unsigned long)id.jedec,
                   (unsigned long)id.size, id.sr1, id.sr2);
        return true;
    }
    if (sscanf(cmd, "NPCXREAD %6x%n", &addr, &used) == 1 && !cmd[used]) {
        uint8_t page[NPCX_PAGE_SIZE];
        if (!npcx_read_page(addr, page)) { usb_printf("ERR %s\n", npcx_error()); return true; }
        usb_printf("NPCXREAD %06X ", addr);
        for (unsigned i=0; i<sizeof page; ++i) usb_printf("%02X", page[i]);
        usb_puts(""); return true;
    }
    if (sscanf(cmd, "NPCXERASE %6x%n", &addr, &used) == 1 && !cmd[used]) {
        if (!npcx_erase_sector(addr)) usb_printf("ERR %s\n", npcx_error());
        else usb_printf("NPCXERASE %06X OK\n", addr);
        return true;
    }
    if (!strncmp(cmd, "NPCXWRITE ", 10)) {
        uint8_t page[NPCX_PAGE_SIZE]; char hex[NPCX_PAGE_SIZE*2+1]; size_t len;
        if (sscanf(cmd, "NPCXWRITE %6x %512s%n", &addr, hex, &used) != 2 || cmd[used] ||
            !parse_hex(hex, page, sizeof page, &len) || len != sizeof page) {
            usb_puts("ERR NPCX_ARGUMENT"); return true;
        }
        if (!npcx_write_page(addr, page)) usb_printf("ERR %s\n", npcx_error());
        else usb_printf("NPCXWRITE %06X OK\n", addr);
        return true;
    }
    usb_puts("ERR NPCX_ARGUMENT"); return true;
}
