/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Independent flash/EEPROM/register model, production driver and USB router. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "mec1663.h"
#include "arc.h"
#include "usb_commands.h"
#include "usb_output.h"
#include "i2c_bus.h"
static uint8_t flash[288*1024], ee[2048], expected[262144], page[256];
static unsigned erases, programs, samples, last_address=~0u;
static uint32_t command, address, config=2, wdt=0x13, core, soc=0x0142;
static bool opened, after_open, changed, io_failed;
static uint64_t now;
static const char *fault;
uint sda_pin=3,scl_pin=2;
const char *i2c_error="I2C";
uint64_t time_us_64(void) { return now+=1; }
void sleep_us(uint64_t us) { now+=us; }
bool valid_pin(uint pin) { return pin<=22 || (pin>=26 && pin<=28); }
void arc_set_deadline(unsigned ms) { (void)ms; }
const char *arc_error(void) { return "INJECTED_ARC_IO"; }
bool arc_open(unsigned a,unsigned b,unsigned c,unsigned d,int e,uint32_t *id) {
    assert(a!=b && b!=c && c!=d); (void)e;
    *id=0x200024b1; opened=true; return true;
}
void arc_close(void) { opened=false; }
bool arc_halt(void) { if (!strcmp(fault,"halt")) return false; core|=1; return true; }
bool arc_resume(void) { core&=~1u; return true; }
static bool broken(void) {
    if (io_failed) return true;
    if (after_open && !strcmp(fault,"io")) { io_failed=true; return true; }
    return false;
}
bool arc_read(uint32_t a,bool aux,uint32_t *v) {
    assert(opened);
    if (broken()) return false;
    if (aux) { assert(a==10); *v=core; return true; }
    switch (a) {
    case 0xffff20: *v=!strcmp(fault,"id")?0:soc; return true;
    case 0xf00404: *v=wdt; return true;
    case 0xff3910: *v=config; return true;
    case 0xff3908: *v=command; return true;
    case 0xff390c:
        *v=!strcmp(fault,"boot")?0x20:!strcmp(fault,"data")?0x40:!strcmp(fault,"bootlock")?8:0;
        if (!strcmp(fault,"busy_entry") || (after_open && !strcmp(fault,"stuck"))) { *v|=1; now+=100000; }
        if (after_open && !strcmp(fault,"fifo") && (command&3)==2) { *v|=2; now+=100000; }
        return true;
    case 0xff3900:
        assert((command&3)==1 && address<262144 && !(config&256));
        memcpy(v,flash+address,4);
        if (!strcmp(fault,"glitch") && samples%3==1) *v^=0x01000000;
        if (!strcmp(fault,"unstable")) *v^=samples;
        return true;
    default: assert(!"unexpected read / EEPROM touched"); return false;
    }
}
bool arc_write(uint32_t a,bool aux,uint32_t v) {
    assert(opened && !aux);
    if (broken()) return false;
    switch (a) {
    case 0xf00404:
        if (!strcmp(fault,"wdt")) return true;
        wdt=(v&~2u)|(wdt&2); return true;
    case 0xff3910:
        assert(!(v&256)); config=v; return true;
    case 0xff390c: assert(v==0x700); return true;
    case 0xff3908:
        if (!strcmp(fault,"cleanup") && changed && v==0) return false;
        assert(v==0 || v==0x100 || v==0x101 || v==0x103 || v==0x106);
        command=v; return true;
    case 0xff3904:
        assert(config&1); assert(v<262144 && !(v&3)); address=v;
        if (v!=last_address) { samples=0; last_address=v; }
        samples++;
        if ((command&3)==3) {
            assert(!(v%2048) && !(wdt&1) && (core&1));
            if (strcmp(fault,"ignoreerase")) memset(flash+v,255,2048);
            erases++; changed=true;
        }
        return true;
    case 0xff3900:
        assert(command==0x106 && address<262144 && !(config&256) && !(wdt&1) && (core&1));
        for (unsigned i=0;i<4;i++) flash[address+i]&=(uint8_t)(v>>(i*8));
        if (!strcmp(fault,"corrupt")) flash[address]^=1;
        address+=4; programs++; changed=true; return true;
    default: assert(!"unexpected write / EEPROM touched"); return false;
    }
}
void release_bus(void) { assert(!opened); }
void dbgr_end_session(void) { release_bus(); }
void dbgr_hold_tick(void) {}
bool ene_close(void) { return true; }
bool ene_is_open(void) { return false; }
bool ene_command(char *s) { (void)s; return false; }
bool ite_command(char *s) { (void)s; usb_puts("ITE_DISPATCH"); return true; }
bool pd_command(char *s) { if(strncmp(s,"PD",2)) return false; usb_puts("PD_DISPATCH"); return true; }
bool smb_active(void) { return false; }
void smb_close(void) {}
void smb_tick(void) {}
bool smb_command(char *s) { if(strncmp(s,"SMB",3)) return false; usb_puts("SMB_DISPATCH"); return true; }
void bus_set_deadline(unsigned n) { (void)n; }
unsigned bus_timing(void) { return 5; }
static void preserved(void) {
    for (unsigned i=262144;i<sizeof flash;i++) assert(flash[i]==(uint8_t)(i*11+23));
    for (unsigned i=0;i<sizeof ee;i++) assert(ee[i]==(uint8_t)(i*7+9));
}
int main(int argc,char **argv) {
    fault=argc>1?argv[1]:"normal";
    for (unsigned i=0;i<sizeof flash;i++) flash[i]=(uint8_t)(i*11+23);
    for (unsigned i=0;i<sizeof ee;i++) ee[i]=(uint8_t)(i*7+9);
    for (unsigned i=0;i<sizeof expected;i++) expected[i]=(uint8_t)(i*17+(i>>10));
    if (!strcmp(fault,"halted")) core=1;
    mec1663_identity id;
    if (!mec1663_open(3,2,4,5,-1,&id)) {
        printf("OPEN_ERROR %s RELEASED=%u MUTATIONS=%u\n",mec1663_error(),!opened,erases+programs);
        preserved(); return 0;
    }
    after_open=true;
    if (!strcmp(fault,"parser")) {
        for (int i=2;i<argc;i++) { char cmd[640]; snprintf(cmd,sizeof cmd,"%s",argv[i]); usb_command(cmd); }
        mec1663_close(); preserved(); return 0;
    }
    if (!strcmp(fault,"reset")) core=0;
    if (!strcmp(fault,"identity")) soc++;
    if (!strcmp(fault,"configuration")) config^=2;
    if (!strcmp(fault,"expiry")) { now+=31000000; mec1663_tick(); }
    else if (!strcmp(fault,"bounds")) {
        assert(!mec1663_erase(262144)); assert(!mec1663_write(1,page));
        puts("BOUNDS_REJECTED");
    } else if (!strcmp(fault,"read") || !strcmp(fault,"halted") || !strcmp(fault,"glitch")) {
        for (unsigned i=0;i<262144;i+=256) { assert(mec1663_read(i,page)); assert(!memcmp(page,flash+i,256)); }
        assert(!erases && !programs); puts("READ_COMPLETE_NO_FLASH_WRITES");
    } else if (!strcmp(fault,"needs_erase")) {
        memset(page,255,sizeof page); assert(!mec1663_write(0,page)); puts(mec1663_error());
    } else {
        bool okay=true;
        for (unsigned i=0;i<262144 && okay;i+=2048) okay=mec1663_erase(i);
        if (okay && !strcmp(fault,"reopen")) {
            assert(mec1663_close()); assert(mec1663_open(3,2,4,5,-1,&id));
        }
        for (unsigned i=0;i<262144 && okay;i+=256) okay=mec1663_write(i,expected+i);
        if (okay) {
            for (unsigned i=0;i<262144;i+=256) { assert(mec1663_read(i,page)); assert(!memcmp(page,expected+i,256)); }
            assert(erases==128 && programs==65536);
            puts("FULL_256K_ROUNDTRIP_EEPROM_AND_TAIL_PRESERVED");
        } else {
            puts(mec1663_error());
            assert(!mec1663_read(0,page)); /* fault latched */
        }
    }
    bool closed=mec1663_close();
    preserved();
    printf("CLOSE=%u RELEASED=%u HALTED=%u WDT=%u\n",closed,!opened,(core&1)!=0,(wdt&1)!=0);
}
