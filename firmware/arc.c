/* SPDX-License-Identifier: GPL-2.0-or-later */
/* ARC transactions follow Glasgow debug/arc (0BSD, Glasgow contributors).
 * See docs/THIRD_PARTY.md. Scans end in UPDATE, never implicitly in IDLE:
 * entering IDLE launches the transaction, even if an intermediate register
 * is still being prepared. No target code or RAM loader is executed. */
#include "arc.h"
#include "jtag_io.h"
#include "pico/stdlib.h"
#include <stddef.h>
static bool opened;
static enum { RESET, IDLE, UPDATE } state;
static uint64_t budget;
static const char *error_text = "ARC_NOT_OPEN";
const char *arc_error(void) { return error_text; }
void arc_set_deadline(unsigned ms) { budget = ms ? time_us_64()+(uint64_t)ms*1000 : 0; }
static bool fail(const char *error) { error_text=error; return false; }
static bool clock_bits(unsigned n, uint32_t tms, uint32_t tdi, uint32_t *tdo) {
    if (budget && time_us_64() >= budget) return fail("ARC_COMMAND_TIMEOUT");
    return jtag_io_clock(n,tms,tdi,tdo) || fail("ARC_JTAG_IO");
}
static bool scan(bool ir, unsigned count, uint32_t out, uint32_t *in) {
    /* RESET -> IDLE -> SELECT_DR; UPDATE -> SELECT_DR; IDLE -> SELECT_DR. */
    if (state == RESET && !clock_bits(1,0,0,NULL)) return false;
    if (!clock_bits(ir?4:3,ir?3:1,0,NULL)) return false;
    if (!clock_bits(count,1u<<(count-1),out,in) || !clock_bits(1,1,0,NULL)) return false;
    state=UPDATE; return true;
}
static bool reg(unsigned ir, unsigned bits, uint32_t out, uint32_t *in) {
    return scan(true,4,ir,NULL) && scan(false,bits,out,in);
}
static bool transaction(unsigned command) {
    if (!reg(9,4,command,NULL) || !clock_bits(2,0,0,NULL)) return false;
    state=IDLE;
    if (!scan(true,4,8,NULL)) return false;
    uint64_t timeout=time_us_64()+100000;
    uint32_t status;
    do {
        if (!scan(false,4,0,&status)) return false;
        if (status&2) return fail("ARC_BUS_FAULT");
        if (status&4) return true;
    } while (time_us_64()<timeout);
    return fail("ARC_READY_TIMEOUT");
}
void arc_close(void) { jtag_io_close(); opened=false; }
bool arc_open(unsigned tms, unsigned tck, unsigned tdi, unsigned tdo, int trst, uint32_t *id) {
    arc_close(); *id=0;
    if (!jtag_io_open(tms,tck,tdi,tdo,trst)) return fail("ARC_JTAG_PINS_OR_RESOURCE");
    opened=true; state=RESET;
    if (!clock_bits(6,63,0,NULL) || !scan(false,32,0,id)) goto failed;
    if (((*id>>1)&0x7ff)!=0x258 || ((*id>>12)&63)!=2 || !(*id&1)) {
        fail("ARC_DEBUG_TAP"); goto failed;
    }
    return true;
failed:
    arc_close(); return false;
}
bool arc_read(uint32_t address, bool aux, uint32_t *value) {
    if (!opened) return fail("ARC_NOT_OPEN");
    if (!aux && (address&3)) return fail("ARC_ALIGNMENT");
    return reg(10,32,address,NULL) && transaction(aux?6:4) && reg(11,32,0,value);
}
bool arc_write(uint32_t address, bool aux, uint32_t value) {
    if (!opened) return fail("ARC_NOT_OPEN");
    if (!aux && (address&3)) return fail("ARC_ALIGNMENT");
    return reg(10,32,address,NULL) && reg(11,32,value,NULL) && transaction(aux?2:0);
}
bool arc_halt(void) {
    uint32_t debug,status;
    if (!arc_read(5,true,&debug) || !arc_write(5,true,debug|2) || !arc_write(5,true,debug&~2u)) return false;
    uint64_t timeout=time_us_64()+500000;
    do {
        if (!arc_read(10,true,&status)) return false;
        if (status&1) return true;
    } while (time_us_64()<timeout);
    return fail("ARC_HALT_TIMEOUT");
}
bool arc_resume(void) {
    uint32_t status;
    return arc_read(10,true,&status) && arc_write(10,true,status&~1u) &&
           arc_read(10,true,&status) && (!(status&1) || fail("ARC_RESUME_FAILED"));
}
