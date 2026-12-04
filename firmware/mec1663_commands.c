/* SPDX-License-Identifier: GPL-2.0-or-later */
#include <stdio.h>
#include <string.h>
#include "mec1663.h"
#include "command_parse.h"
#include "device_runtime.h"
#include "i2c_bus.h"
#include "usb_output.h"
static uint8_t page[MEC1663_PAGE];
static char hex[MEC1663_PAGE*2+1];
bool mec1663_command(char *cmd) {
    if (strncmp(cmd,"MEC16",5)) return false;
    if (!strcmp(cmd,"MEC16CLOSE")) { usb_puts(mec1663_close()?"OK":"ERR MEC16_CLOSE"); return true; }
    if (!strcmp(cmd,"MEC16CHECK")) {
        if (mec1663_check()) usb_puts("MEC16CHECK OK");
        else usb_printf("ERR %s\n",mec1663_error());
        return true;
    }
    int used=0,trst;
    unsigned tms,tck,tdi,tdo,addr;
    if (!strncmp(cmd,"MEC16OPEN ",10)) {
        if (sscanf(cmd,"MEC16OPEN %2u %2u %2u %2u %3d%n",&tms,&tck,&tdi,&tdo,&trst,&used)!=5 || cmd[used]) goto argument;
        unsigned pins[]={tms,tck,tdi,tdo};
        for (unsigned i=0;i<4;i++) {
            if (!valid_pin(pins[i]) || (int)pins[i]==trst) goto argument;
            for (unsigned j=0;j<i;j++) if (pins[i]==pins[j]) goto argument;
        }
        if (trst < -1 || (trst>=0 && !valid_pin((unsigned)trst))) goto argument;
        if (!device_end_session()) { usb_puts("ERR EC_CLOSE"); return true; }
        release_bus();
        mec1663_identity id;
        if (!mec1663_open(tms,tck,tdi,tdo,trst,&id)) {
            usb_printf("ERR %s TAP=%08lX SOC=%04lX\n",mec1663_error(),(unsigned long)id.tap,(unsigned long)id.soc);
            return true;
        }
        usb_printf("MEC16OPEN TAP=%08lX SOC=%04lX SIZE=262144 STATUS=%08lX WRITABLE=%u\n",
                   (unsigned long)id.tap,(unsigned long)id.soc,(unsigned long)id.status,id.writable?1:0);
        return true;
    }
    if (sscanf(cmd,"MEC16READ %6x%n",&addr,&used)==1 && !cmd[used]) {
        if (!mec1663_read(addr,page)) usb_printf("ERR %s\n",mec1663_error());
        else {
            static const char digits[]="0123456789ABCDEF";
            for (unsigned i=0;i<sizeof page;i++) { hex[2*i]=digits[page[i]>>4]; hex[2*i+1]=digits[page[i]&15]; }
            hex[sizeof hex-1]=0;
            usb_printf("MEC16READ %06X %s\n",addr,hex);
        }
        return true;
    }
    if (sscanf(cmd,"MEC16ERASE %6x%n",&addr,&used)==1 && !cmd[used]) {
        if (!mec1663_erase(addr)) usb_printf("ERR %s\n",mec1663_error());
        else usb_printf("MEC16ERASE %06X OK\n",addr);
        return true;
    }
    if (!strncmp(cmd,"MEC16WRITE ",11)) {
        size_t length;
        if (sscanf(cmd,"MEC16WRITE %6x %512s%n",&addr,hex,&used)!=2 || cmd[used] ||
            !parse_hex(hex,page,sizeof page,&length) || length!=sizeof page) goto argument;
        if (!mec1663_write(addr,page)) usb_printf("ERR %s\n",mec1663_error());
        else usb_printf("MEC16WRITE %06X OK\n",addr);
        return true;
    }
argument:
    usb_puts("ERR MEC16_ARGUMENT"); return true;
}
