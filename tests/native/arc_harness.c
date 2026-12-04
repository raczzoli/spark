/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Independent IEEE 1149.1 TAP and ARC debug transaction model. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "arc.h"
#include "jtag_io.h"
static const unsigned next[16][2]={
    {1,0},{1,2},{3,9},{4,5},{4,5},{6,8},{6,7},{4,8},
    {1,2},{10,0},{11,12},{11,12},{13,15},{13,14},{11,15},{1,2}};
static unsigned state, ir, command, transactions, writes;
static uint32_t shift, address, data, memory, debug, core;
static bool opened, armed;
static const char *fault;
static uint64_t now;
uint64_t time_us_64(void) { return now+=100; }
const char *unused;
bool jtag_io_open(unsigned tms,unsigned tck,unsigned tdi,unsigned tdo,int trst) {
    assert(tms==3 && tck==2 && tdi==4 && tdo==5 && trst==-1);
    state=0; ir=12; opened=true; return true;
}
void jtag_io_close(void) { opened=false; }
static void execute(void) {
    if (!armed) return;
    transactions++;
    bool aux=(command&3)==2;
    assert(aux || address==0x1000);
    uint32_t *target=aux?(address==5?&debug:address==10?&core:&memory):&memory;
    if (command&4) data=*target;
    else {
        *target=data; writes++;
        if (aux && address==5 && (data&2) && strcmp(fault,"halt")) core|=1;
    }
}
bool jtag_io_clock(unsigned count,uint32_t tms,uint32_t tdi,uint32_t *tdo) {
    assert(opened && count && count<=32);
    if (!strcmp(fault,"io")) return false;
    uint32_t response=0;
    for (unsigned bit=0;bit<count;bit++) {
        if (state==4 || state==11) {
            unsigned width=state==11?4:(ir==8 || ir==9)?4:32;
            response|=(shift&1)<<bit;
            shift=(shift>>1)|(((tdi>>bit)&1)<<(width-1));
        }
        unsigned previous=state;
        state=next[state][(tms>>bit)&1];
        if (state==0) { ir=12; armed=false; }
        if (state==10) shift=1;
        if (state==3) {
            if (ir==12) shift=!strcmp(fault,"id")?0x02202445:0x200024b1;
            else if (ir==8) shift=!strcmp(fault,"bus")?2:!strcmp(fault,"timeout")?0:4;
            else if (ir==11) shift=data;
            else shift=0;
        }
        if (state==15) ir=shift&15;
        if (state==8) {
            if (ir==10) address=shift;
            if (ir==11) data=shift;
            if (ir==9) { command=shift&15; armed=true; }
        }
        if (state==1 && previous!=1) execute();
    }
    if (tdo) *tdo=response;
    return true;
}
int main(int argc,char **argv) {
    fault=argc>1?argv[1]:"normal";
    uint32_t id,value;
    arc_set_deadline(!strcmp(fault,"budget")?1:30000);
    if (!arc_open(3,2,4,5,-1,&id)) { printf("%s RELEASED=%u\n",arc_error(),!opened); return 0; }
    if (!strcmp(fault,"halt")) {
        assert(!arc_halt()); puts(arc_error()); arc_close(); return 0;
    }
    if (!arc_write(0x1000,false,0xdeadbeef)) { puts(arc_error()); arc_close(); return 0; }
    assert(arc_read(0x1000,false,&value) && value==0xdeadbeef);
    assert(transactions==2 && writes==1); /* no accidental IDLE launch */
    assert(arc_halt() && (core&1));
    assert(arc_resume() && !(core&1));
    assert(!arc_read(0x1001,false,&value));
    arc_close(); assert(!opened);
    puts("TAP_ROUNDTRIP_EXACT_TRANSACTIONS_HALT_RESUME");
}
