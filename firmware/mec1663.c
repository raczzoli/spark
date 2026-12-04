/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Flash sequence and repeated-sample reads adapted from Glasgow program/mec16xx,
 * Copyright Glasgow Interface Explorer contributors, 0BSD. See THIRD_PARTY.
 * MEC1663 geometry: fixed 256 KiB main array, 2 KiB erase pages. EEPROM and
 * emergency mass erase are intentionally never addressed by this engine. */
#include "mec1663.h"
#include "arc.h"
#include "pico/stdlib.h"
#include <string.h>
#define DATA 0xff3900u
#define ADDRESS 0xff3904u
#define COMMAND 0xff3908u
#define STATUS 0xff390cu
#define CONFIG 0xff3910u
#define SOC 0xffff20u
#define WDT 0xf00404u
static bool active, ready, fault, mutated, was_halted, saved_wdt, saved_config;
static uint32_t old_wdt, old_config, session_config, identity;
static uint64_t touched;
static const char *error_text="MEC16_NOT_OPEN";
const char *mec1663_error(void) { return error_text; }
bool mec1663_active(void) { return active; }
static bool fail(const char *error) { error_text=error; fault=true; return false; }
static bool rd(uint32_t addr, uint32_t *value) { return arc_read(addr,false,value) || fail(arc_error()); }
static bool wr(uint32_t addr, uint32_t value) { return arc_write(addr,false,value) || fail(arc_error()); }
static bool wait_status(unsigned mask, unsigned timeout_us) {
    uint64_t deadline=time_us_64()+timeout_us;
    uint32_t status;
    do {
        if (!rd(STATUS,&status)) return false;
        if (status&0x700) return fail((status&0x400)?"MEC16_FLASH_PROTECTED":"MEC16_FLASH_ERROR");
        if (!(status&mask)) return true;
    } while (time_us_64()<deadline);
    return fail("MEC16_FLASH_TIMEOUT");
}
static bool standby(void) { return wr(COMMAND,0x100) && wait_status(1,500000); }
static bool clean(void) { return wr(COMMAND,0x100) && wr(STATUS,0x700) && wait_status(1,500000); }
static bool range(uint32_t address, unsigned length) {
    return (!(address%length) && address<=MEC1663_SIZE-length) || fail("MEC16_RANGE");
}
bool mec1663_check(void) {
    if (!active || !ready || fault) return fail("MEC16_SESSION_LOST");
    uint32_t status,soc,config,wdt,command;
    if (!arc_read(10,true,&status)) return fail(arc_error());
    if (!(status&1)) return fail("MEC16_CORE_RUNNING");
    if (!rd(SOC,&soc) || !rd(CONFIG,&config) || !rd(WDT,&wdt) || !rd(COMMAND,&command)) return false;
    if ((soc&0xffff)!=identity) return fail("MEC16_ID_CHANGED");
    if ((config&0x7ff)!=(session_config&0x7ff) || (wdt&1) || command!=0x100)
        return fail("MEC16_CONFIG_CHANGED");
    if (!rd(STATUS,&status)) return false;
    if (status&0x60) return fail("MEC16_FLASH_READ_PROTECTED");
    if (status&0x701) return fail("MEC16_FLASH_ERROR");
    touched=time_us_64(); return true;
}
static bool writable(void) {
    uint32_t status;
    if (!rd(STATUS,&status)) return false;
    return !(status&0x68) || fail("MEC16_FLASH_PROTECTED");
}
bool mec1663_close(void) {
    if (!active) return true;
    bool okay=true;
    arc_set_deadline(1500);
    /* A failed cleanup must never restart the EC. Keep separate flags so an
     * incomplete entry restores only the registers actually saved. */
    if (saved_config) {
        okay=wr(COMMAND,0x100) && wait_status(1,500000);
        if (okay) okay=wr(COMMAND,0) && wr(CONFIG,old_config);
    }
    if (okay && !mutated && !fault) {
        if (saved_wdt) okay=wr(WDT,old_wdt&~2u); /* bit 1 is W1C */
        if (okay && ready && !was_halted) okay=arc_resume();
    }
    arc_close(); active=ready=false;
    return okay;
}
bool mec1663_open(unsigned tms,unsigned tck,unsigned tdi,unsigned tdo,int trst,mec1663_identity *id) {
    memset(id,0,sizeof *id);
    if (!mec1663_close()) return fail("MEC16_CLOSE");
    fault=mutated=saved_config=saved_wdt=ready=false;
    arc_set_deadline(30000);
    if (!arc_open(tms,tck,tdi,tdo,trst,&id->tap)) return fail(arc_error());
    active=true;
    uint32_t status,soc,check;
    if (!rd(SOC,&soc)) goto failed;
    id->soc=identity=soc&0xffff;
    /* ARC TAP identifies the architecture. Retain the actual silicon bytes;
     * model selection supplies MEC1663, as in the reference programmer. */
    if (!(soc&255) || (soc&255)==255 || ((soc>>8)&255)==255) { fail("MEC16_ID"); goto failed; }
    if (!arc_read(10,true,&status)) { fail(arc_error()); goto failed; }
    was_halted=(status&1)!=0;
    if (!arc_halt()) { fail(arc_error()); goto failed; }
    if (!rd(WDT,&old_wdt)) goto failed;
    saved_wdt=true;
    if (!wr(WDT,old_wdt&~3u) || !rd(WDT,&check)) goto failed;
    if (check&1) { fail("MEC16_WATCHDOG"); goto failed; }
    if (!rd(CONFIG,&old_config) || !rd(STATUS,&status)) goto failed;
    id->status=status;
    if (status&1) { fail("MEC16_FLASH_BUSY"); goto failed; }
    if (status&0x60) { fail("MEC16_FLASH_READ_PROTECTED"); goto failed; }
    saved_config=true;
    session_config=(old_config|1u)&~0x102u; /* register control, main array, no host control */
    if (!wr(CONFIG,session_config) || !clean()) goto failed;
    ready=true;
    if (!mec1663_check()) goto failed;
    if (!rd(STATUS,&status)) goto failed;
    id->status=status;
    id->writable=!(status&8);
    return true;
failed: {
    const char *reason=error_text;
    mec1663_close(); error_text=reason; return false;
    }
}
static bool read_word(uint32_t addr,uint32_t *value) {
    uint32_t sample[3];
    if (!wr(COMMAND,0x101)) return false;
    for (unsigned i=0;i<3;i++) {
        if (!wr(ADDRESS,addr) || !wait_status(1,500000) || !rd(DATA,&sample[i])) return false;
        if (i==1 && sample[0]==sample[1]) { *value=sample[0]; return true; }
    }
    if (sample[2]==sample[0] || sample[2]==sample[1]) { *value=sample[2]; return true; }
    return fail("MEC16_UNSTABLE_READ");
}
static bool read_page(uint32_t addr,uint8_t *data) {
    for (unsigned i=0;i<MEC1663_PAGE;i+=4) {
        uint32_t word;
        if (!read_word(addr+i,&word)) return false;
        for (unsigned j=0;j<4;j++) data[i+j]=(uint8_t)(word>>(8*j));
    }
    return standby();
}
bool mec1663_read(uint32_t addr,uint8_t *data) {
    return range(addr,MEC1663_PAGE) && mec1663_check() && clean() && read_page(addr,data);
}
bool mec1663_erase(uint32_t addr) {
    if (!range(addr,MEC1663_SECTOR) || !mec1663_check() || !writable() || !clean()) return false;
    mutated=true; /* latch before the first potentially destructive command */
    if (!wr(COMMAND,0x103) || !wr(ADDRESS,addr) || !wait_status(1,3000000) || !standby()) return false;
    for (unsigned i=0;i<MEC1663_SECTOR;i+=4) {
        uint32_t word;
        if (!read_word(addr+i,&word)) return false;
        if (word!=0xffffffffu) return fail("MEC16_ERASE_VERIFY");
    }
    return standby();
}
bool mec1663_write(uint32_t addr,const uint8_t *data) {
    if (!range(addr,MEC1663_PAGE) || !mec1663_check() || !writable() || !clean()) return false;
    /* Check every word before programming any of the page. */
    for (unsigned i=0;i<MEC1663_PAGE;i+=4) {
        uint32_t word;
        if (!read_word(addr+i,&word)) return false;
        for (unsigned j=0;j<4;j++)
            if (((uint8_t)(word>>(8*j))&data[i+j])!=data[i+j]) return fail("MEC16_NEEDS_ERASE");
    }
    if (!standby()) return false;
    mutated=true;
    if (!wr(COMMAND,0x106) || !wr(ADDRESS,addr) || !wait_status(1,500000)) return false;
    for (unsigned i=0;i<MEC1663_PAGE;i+=4) {
        uint32_t word=0;
        for (unsigned j=0;j<4;j++) word|=(uint32_t)data[i+j]<<(8*j);
        if (!wait_status(2,500000) || !wr(DATA,word)) return false;
    }
    if (!wait_status(1,500000) || !standby()) return false;
    for (unsigned i=0;i<MEC1663_PAGE;i+=4) {
        uint32_t word;
        if (!read_word(addr+i,&word)) return false;
        for (unsigned j=0;j<4;j++)
            if ((uint8_t)(word>>(8*j))!=data[i+j]) return fail("MEC16_WRITE_VERIFY");
    }
    return standby();
}
void mec1663_tick(void) {
    if (active && time_us_64()-touched>=30000000u) mec1663_close();
}
