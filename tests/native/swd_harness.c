/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Independent SW-DP slave on GPIO edges: real production SWD/ADIv5 code. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "swd.h"
#include "hardware/gpio.h"

static bool dirs[32], pins[32], running;
static unsigned window, input_clock, ack, req, data_clock, parity_bit, sample;
static uint32_t wire_data, write_data, select_reg, csw, tar, posted;
static uint8_t memory[4096];
static uint64_t now;
static unsigned writes, requests, waits, host_turns;
static const char *fault;
static bool write_phase;
static unsigned parity(uint32_t v) { unsigned p=0; for (;v;v>>=1) p^=v&1; return p; }
bool valid_pin(uint p) { return p<=22 || (p>=26 && p<=28); }
uint64_t time_us_64(void) { return ++now; }
void busy_wait_us(uint64_t us) { now += us; }
void sleep_us(uint64_t us) { now += us; }
void gpio_init(uint p) { dirs[p]=false; pins[p]=false; }
void gpio_disable_pulls(uint p) { (void)p; }
void gpio_set_function(uint p, uint f) { (void)p; (void)f; }
static uint32_t mem_read(void) {
    assert(tar>=0x20000000 && tar<0x20001000);
    unsigned off=tar-0x20000000;
    if ((csw&7)==0) return (uint32_t)memory[off] << ((tar&3)*8);
    assert((csw&7)==2 && !(tar&3));
    uint32_t v=0; for (unsigned i=0;i<4;i++) v |= (uint32_t)memory[off+i] << (8*i);
    return v;
}
static void mem_write(uint32_t v) {
    assert(tar>=0x20000000 && tar<0x20001000);
    unsigned off=tar-0x20000000; writes++;
    if ((csw&7)==0) memory[off]=(uint8_t)(v >> ((tar&3)*8));
    else {
        assert((csw&7)==2 && !(tar&3));
        for (unsigned i=0;i<4;i++) memory[off+i]=(uint8_t)(v>>(i*8));
    }
}
static uint32_t read_reg(void) {
    bool ap=req&1; unsigned reg=req&12;
    if (!ap) {
        if (reg==0) return !strcmp(fault,"dpid") ? 0x12345679 : 0x2ba01477;
        if (reg==4) return !strcmp(fault,"power") ? 0x50000000 :
            running && !strcmp(fault,"sticky") ? 0xf0000020 : 0xf0000000;
        if (reg==12) return posted;
        assert(0);
    }
    uint32_t result=posted;
    if (select_reg==0xf0 && reg==12) posted=!strcmp(fault,"ap") ? 0 : 0x24770011;
    else if (reg==12) posted=mem_read();
    else assert(0);
    return result;
}
static void write_reg(uint32_t v) {
    unsigned reg=req&12;
    if (!(req&1)) { if(reg==8) select_reg=v; return; }
    if (reg==0) csw=v;
    else if (reg==4) tar=v;
    else if (reg==12) mem_write(v);
    else assert(0);
}
void gpio_set_dir(uint p, bool output) {
    if(p==3 && dirs[p] && !output) {
        /* Releasing pins after the final low idle clocks is not a request. */
        if (!(window & 255)) { dirs[p]=output; return; }
        assert((window&0xc1)==0x81);
        req=(window>>1)&15;
        assert(((window>>5)&1)==parity(req));
        input_clock=0; data_clock=0; write_phase=false; requests++;
        ack=1;
        if(running && !strcmp(fault,"wait") && waits++<3) ack=2;
        if(running && !strcmp(fault,"timeout")) ack=2;
        if(running && !strcmp(fault,"fault")) ack=4;
        if(running && !strcmp(fault,"noack")) ack=7;
        if(ack==1 && (req&2)) wire_data=read_reg();
    }
    if(p==3 && !dirs[p] && output && requests) {
        host_turns++;
        if(ack==1 && !(req&2)) { write_phase=true; data_clock=0; write_data=0; }
    }
    dirs[p]=output;
}
void gpio_put(uint p, bool value) {
    bool rising=p==2 && !pins[p] && value;
    pins[p]=value;
    if(!rising) return;
    if(dirs[3]) {
        window=(window>>1)|((unsigned)pins[3]<<7);
        if(write_phase) {
            if(data_clock<32) write_data |= (uint32_t)pins[3] << data_clock;
            else { assert(parity(write_data)==pins[3]); write_reg(write_data); write_phase=false; }
            data_clock++;
        }
    } else {
        if(input_clock==0) sample=0; /* turnaround */
        else if(input_clock<=3) sample=(ack>>(input_clock-1))&1;
        else if((req&2) && ack==1 && input_clock<=35) sample=(wire_data>>(input_clock-4))&1;
        else if((req&2) && ack==1 && input_clock==36) {
            parity_bit=parity(wire_data);
            sample=parity_bit ^ (running && !strcmp(fault,"parity"));
        } else sample=0;
        input_clock++;
    }
}
bool gpio_get(uint p) { return p==3 && !dirs[3] ? sample : pins[p]; }
int main(int argc, char **argv) {
    fault=argc>1 ? argv[1] : "normal";
    uint32_t id=0;
    if(!swd_open(3,2,&id)) {
        printf("OPEN_ERROR %s RELEASED=%u\n",swd_error(),!dirs[2]&&!dirs[3]); return 0;
    }
    assert(id==0x2ba01477); running=true;
    if(!strcmp(fault,"deadline")) { swd_set_deadline(1); now+=2000; }
    if(strcmp(fault,"normal") && strcmp(fault,"wait")) {
        uint32_t value=0xdeadbeef;
        bool okay=swd_read32(0x20000000,&value);
        assert(!okay && value==0xdeadbeef && writes==0);
        printf("ERROR %s REQUESTS=%u TIME=%llu\n",swd_error(),requests,(unsigned long long)now);
    } else {
        uint32_t v;
        for(unsigned i=0;i<4096;i+=4) {
            assert(swd_write32(0x20000000+i,0xa5cc0000|i));
            assert(swd_read32(0x20000000+i,&v) && v==(0xa5cc0000|i));
        }
        for(unsigned i=0;i<4096;i++) {
            uint8_t b;
            assert(swd_write8(0x20000000+i,(uint8_t)(i^0x5a)));
            assert(swd_read8(0x20000000+i,&b) && b==(uint8_t)(i^0x5a));
        }
        unsigned before=requests;
        assert(!swd_read32(0x20000001,&v) && requests==before);
        printf("ROUNDTRIP WORDS=1024 BYTES=4096 POSTED_READS BYTE_LANES BOUNDARIES WAIT=%u\n",waits);
    }
    swd_close(); assert(!dirs[2]&&!dirs[3]);
    puts("PINS_RELEASED"); return 0;
}
