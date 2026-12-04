/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <stdio.h>
#include <string.h>
#include "mec.h"
#include "command_parse.h"
#include "usb_output.h"
#include "i2c_bus.h"
#include "device_runtime.h"
#include "ec_commands.h"
#include "swd.h"

/* USB commands execute serially on core 0. Keep page/hex buffers off the MCU
 * stack, leaving room for automatic layout discovery, SWD and interrupts. */
static uint8_t page[MEC_PAGE_SIZE];
static char hex[MEC_PAGE_SIZE*2+1];

bool mec_command(char *cmd) {
    if (strncmp(cmd, "MEC", 3)) return false;
    if (!strcmp(cmd, "MECCLOSE")) {
        usb_puts(mec_close() ? "OK" : "ERR MEC_CLOSE"); return true;
    }
    if (!strcmp(cmd, "MECCHECK")) {
        if (mec_check()) usb_puts("MECCHECK OK");
        else usb_printf("ERR %s\n", mec_error());
        return true;
    }
    int used = 0;
    unsigned dio, clk, addr, cs, offset, size;
    char model[24];
    if (!strncmp(cmd,"MEC3OPEN ",9)) {
        if (sscanf(cmd,"MEC3OPEN %2u %2u%n",&dio,&clk,&used)!=2 || cmd[used] ||
            !valid_pin(dio) || !valid_pin(clk) || dio==clk) {
            usb_puts("ERR MEC_ARGUMENT"); return true;
        }
        if (!device_end_session()) { usb_puts("ERR EC_CLOSE"); return true; }
        release_bus(); swd_set_deadline(ec_command_budget(cmd));
        mec_identity id;
        if (!mec_open_auto1503(dio,clk,&id)) {
            usb_printf("ERR %s DPIDR=%08lX SOC=%08lX\n",mec_error(),(unsigned long)id.dpidr,(unsigned long)id.soc);
            return true;
        }
        usb_printf("MEC3OPEN DPIDR=%08lX SOC=%08lX CAPACITY=%lu COUNT=%u "
                   "BASE0=%08lX SPAN0=%lu PAYLOAD0=%lu LENGTH0=%lu FLAGS0=%02X "
                   "BASE1=%08lX SPAN1=%lu PAYLOAD1=%lu LENGTH1=%lu FLAGS1=%02X "
                   "SIZE=%lu BACKEND=%s WRITABLE=%u\n",
                   (unsigned long)id.dpidr,(unsigned long)id.soc,(unsigned long)id.capacity,
                   id.count,(unsigned long)id.bank[0],(unsigned long)id.image[0].span,
                   (unsigned long)id.image[0].payload,(unsigned long)id.image[0].length,id.image[0].flags,
                   (unsigned long)id.bank[1],(unsigned long)id.image[1].span,
                   (unsigned long)id.image[1].payload,(unsigned long)id.image[1].length,id.image[1].flags,
                   (unsigned long)id.size,
                   id.saf?"SAF":"SPI",id.writable?1:0);
        return true;
    }
    if (!strncmp(cmd, "MECOPEN ", 8)) {
        if (sscanf(cmd, "MECOPEN %23s %2u %2u %1u %8x %8x%n", model, &dio, &clk, &cs, &offset, &size, &used) != 6 ||
            cmd[used] || !valid_pin(dio) || !valid_pin(clk) || dio == clk) {
            usb_puts("ERR MEC_ARGUMENT"); return true;
        }
        if (!device_end_session()) { usb_puts("ERR EC_CLOSE"); return true; }
        release_bus();
        /* Closing a previous SWD session consumes its own cleanup budget. */
        swd_set_deadline(ec_command_budget(cmd));
        mec_identity id;
        if (!mec_open(model, dio, clk, cs, offset, size, &id)) {
            usb_printf("ERR %s DPIDR=%08lX SOC=%08lX JEDEC=%06lX\n", mec_error(),
                       (unsigned long)id.dpidr, (unsigned long)id.soc, (unsigned long)id.jedec);
            return true;
        }
        usb_printf("MECOPEN DPIDR=%08lX SOC=%08lX JEDEC=%06lX CAPACITY=%lu OFFSET=%lu SIZE=%lu CS=%u SR1=%02X SR2=%02X SR3=%02X\n",
                   (unsigned long)id.dpidr, (unsigned long)id.soc, (unsigned long)id.jedec,
                   (unsigned long)id.capacity, (unsigned long)id.offset, (unsigned long)id.size, id.cs, id.sr1, id.sr2, id.sr3);
        return true;
    }
    bool automatic=mec_auto_active();
    if (sscanf(cmd, automatic?"MECREAD %8x%n":"MECREAD %6x%n", &addr, &used) == 1 && !cmd[used]) {
        if (!mec_read_page(addr, page)) { usb_printf("ERR %s\n", mec_error()); return true; }
        usb_printf("MECREAD %0*X ", automatic?8:6, addr);
        for (unsigned i=0; i<sizeof page; ++i) usb_printf("%02X", page[i]);
        usb_puts(""); return true;
    }
    if (sscanf(cmd, automatic?"MECERASE %8x%n":"MECERASE %6x%n", &addr, &used) == 1 && !cmd[used]) {
        if (!mec_erase_sector(addr)) usb_printf("ERR %s\n", mec_error());
        else usb_printf("MECERASE %0*X OK\n", automatic?8:6, addr);
        return true;
    }
    if (!strncmp(cmd, "MECWRITE ", 9)) {
        size_t len;
        if (sscanf(cmd, automatic?"MECWRITE %8x %512s%n":"MECWRITE %6x %512s%n", &addr, hex, &used) != 2 || cmd[used] ||
            !parse_hex(hex, page, sizeof page, &len) || len != sizeof page) {
            usb_puts("ERR MEC_ARGUMENT"); return true;
        }
        if (!mec_write_page(addr, page)) usb_printf("ERR %s\n", mec_error());
        else usb_printf("MECWRITE %0*X OK\n", automatic?8:6, addr);
        return true;
    }
    usb_puts("ERR MEC_ARGUMENT"); return true;
}
