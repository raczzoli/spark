/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Independent model of the MEC1503 SAF portal, SRAM DMA and NOR behavior.
 * Register/command facts: Microchip MEC15xx_DFP 1.5.204 MEC1503H_L1_3Y.PIC.
 * No QMSPI access, configuration writes or writes outside the images allowed. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "mec.h"
#include "swd.h"
#include "usb_commands.h"
#include "usb_output.h"
#include "i2c_bus.h"
static uint8_t flash[64*1024*1024], original[64*1024*1024], backup[32*1024*1024];
static uint32_t regs[32], ram[16], original_ram[16], core, wdt=0x201;
static uint32_t soc=0x00201401, capacity=32*1024*1024, chip_base, loc[2]={0x1000,0xc0000};
static unsigned reads, programs, erases, hw_error;
static uint32_t payload_offset[2]={192,192}, payload_length[2]={0x38000,0x38000};
static uint32_t image_end[2], spans[2], total;
static unsigned image_count=2, indexes[2]={0,1};
static bool opened, timeout, io_fault, ignore_erase, corrupt_write;
static uint64_t now;
uint sda_pin=3,scl_pin=2;
const char *i2c_error="I2C";
uint64_t time_us_64(void) { return now+=100; }
void sleep_us(uint64_t us) { now+=us; }
bool valid_pin(uint p) { return p<=22 || (p>=26 && p<=28); }
void release_bus(void) { assert(!opened); }
void dbgr_end_session(void) { release_bus(); }
void dbgr_hold_tick(void) {}
bool ene_close(void) { return true; }
bool ene_is_open(void) { return false; }
bool ene_command(char *cmd) { (void)cmd; return false; }
bool ite_command(char *cmd) { (void)cmd; usb_puts("ITE_DISPATCH"); return true; }
bool pd_command(char *cmd) { (void)cmd; return false; }
bool smb_active(void) { return false; }
void smb_tick(void) {}
void smb_close(void) {}
bool smb_command(char *cmd) { (void)cmd; return false; }
void bus_set_deadline(unsigned ms) { (void)ms; }
unsigned bus_timing(void) { return 5; }
const char *swd_error(void) { return "INJECTED_SWD_FAULT"; }
void swd_set_deadline(unsigned ms) { (void)ms; }
bool swd_open(unsigned data,unsigned clock,uint32_t *id) {
    assert(data!=clock && !opened); *id=0x2ba01477; opened=true; return true;
}
void swd_close(void) { opened=false; }
static void execute(void) {
    uint32_t cmd=regs[6], address=regs[7], op=(cmd>>8)&255, length=cmd>>24;
    assert(!(regs[17]&1) && regs[9]==0x11ffc0 && regs[11]==0);
    assert((cmd&0x00ff00ff)==0x0a && op<=2);
    assert(op==2 ? length==0 : length>0 && length<=64);
    if(op==2) length=4096;
    assert(address<=capacity-length && (address&4095)+length<=4096);
    if(op) {
        bool allowed=false;
        for(unsigned i=0;i<image_count;i++) {
            unsigned x=indexes[i]; uint32_t lo=loc[x]&~4095u,hi=(loc[x]+image_end[x]+4095)&~4095u;
            if(address>=lo && address+length<=hi) allowed=true;
        }
        assert(allowed);
    }
    if(timeout) { regs[17]=1; return; }
    regs[10]=1|hw_error;
    if(hw_error) return;
    if(op==0) { memcpy(ram,flash+address,length); reads+=length; }
    else if(op==1) {
        /* Hardware never programs zero bits back to one without an erase. */
        for(unsigned i=0;i<length;i++) flash[address+i]&=((uint8_t*)ram)[i];
        if(corrupt_write) flash[address+9]^=1;
        programs++;
    } else {
        assert(!(address&4095));
        if(!ignore_erase) memset(flash+address,255,4096);
        erases++;
    }
}
bool swd_read32(uint32_t a,uint32_t *v) {
    if(!opened || io_fault) return false;
    assert(!(a&3));
    if(a==0xe000ed00) *v=0x410fc241;
    else if(a==0xe000edf0) *v=core;
    else if(a==0x40000404) *v=wdt;
    else if(a>=0x11ffc0 && a<0x120000) *v=ram[(a-0x11ffc0)/4];
    else if(a>=0x40008000 && a<0x40008080) *v=regs[(a-0x40008000)/4];
    else { fprintf(stderr,"Unexpected read %08X\n",(unsigned)a); assert(0); }
    return true;
}
bool swd_write32(uint32_t a,uint32_t v) {
    if(!opened || io_fault) return false;
    assert(!(a&3));
    if(a==0xe000edf0) { assert(v>>16==0xa05f); core=(v&15)|((v&2)?1u<<17:0); }
    else if(a==0x40000404) wdt=v;
    else if(a>=0x11ffc0 && a<0x120000) {
        assert(!(regs[17]&1)); ram[(a-0x11ffc0)/4]=v;
    } else if(a==0x40008028) regs[10]&=~v;
    else if(a==0x40008020) { assert(v==1); execute(); }
    else if(a==0x40008018 || a==0x4000801c || a==0x40008024 || a==0x4000802c) {
        assert(!(regs[17]&1)); regs[(a-0x40008000)/4]=v;
    } else { fprintf(stderr,"Unexpected write %08X\n",(unsigned)a); assert(0); }
    return true;
}
bool swd_read8(uint32_t a,uint8_t *v) {
    if(!opened || io_fault) return false;
    assert(a>=0x400fff1c && a<=0x400fff1f);
    *v=(uint8_t)(soc>>((a-0x400fff1c)*8)); return true;
}
bool swd_write8(uint32_t a,uint8_t v) { (void)a; (void)v; assert(0); return false; }
static void put32(uint8_t *p,uint32_t v) { for(unsigned i=0;i<4;i++) p[i]=(uint8_t)(v>>(i*8)); }
static void tag(uint8_t *p,uint32_t offset) {
    put32(p,offset>>8);
    uint8_t c=0;
    for(unsigned i=0;i<3;i++) {
        c^=p[i];
        for(unsigned j=0;j<8;j++) c=(uint8_t)((c<<1)^((c&128)?7:0));
    }
    p[3]=c^0x55;
}
static void images(uint32_t start) {
    tag(flash+start,loc[0]-chip_base); tag(flash+start+4,loc[1]-chip_base);
    memcpy(flash+start+8,"\0\0\0\x55",4);
    for(unsigned i=0;i<2;i++) {
        uint8_t *p=flash+start+loc[i]-chip_base;
        memset(p,255,0x40000); memset(p,0,0xc0); memcpy(p,"PHCM\x01",5);
        put32(p+8,0xe0000); put32(p+12,0xe05a5); put32(p+16,payload_length[i]/64); put32(p+20,payload_offset[i]);
        for(unsigned j=payload_offset[i];j<payload_offset[i]+payload_length[i]+96;j++) p[j]=(uint8_t)(j*17+i);
        /* Deliberately unrelated OEM bytes, including values in alignment gaps. */
        memset(p+160,0x5c,payload_offset[i]-160);
    }
}
static void outside_unchanged(void) {
    for(uint32_t a=0;a<capacity;a++) {
        bool own=false;
        for(unsigned i=0;i<image_count;i++) {
            unsigned x=indexes[i];
            if((a>=loc[x] && a<loc[x]+160) ||
               (a>=loc[x]+payload_offset[x] && a<loc[x]+image_end[x])) own=true;
        }
        if(!own) assert(flash[a]==original[a]);
    }
}
static bool blank(const uint8_t *p,unsigned n) { for(unsigned i=0;i<n;i++) if(p[i]!=255) return false; return true; }
static void expected_backup(void) {
    total=0;
    for(unsigned i=0;i<image_count;i++) {
        unsigned x=indexes[i];
        image_end[x]=payload_offset[x]+payload_length[x]+96+((flash[loc[x]+6]&128)?64:0);
        spans[i]=(image_end[x]+4095)&~4095u;
        assert(total+spans[i]<=sizeof backup);
        memset(backup+total,255,spans[i]);
        memcpy(backup+total,flash+loc[x],160);
        memcpy(backup+total+payload_offset[x],flash+loc[x]+payload_offset[x],image_end[x]-payload_offset[x]);
        total+=spans[i];
    }
}
static void check_erased(void) {
    for(unsigned i=0;i<image_count;i++) {
        unsigned x=indexes[i];
        assert(!memcmp(flash+loc[x],original+loc[x],160));
        assert(blank(flash+loc[x]+payload_offset[x],image_end[x]-payload_offset[x]));
    }
    outside_unchanged();
}
static void roundtrip(void) {
    uint8_t page[256];
    for(unsigned a=0;a<total;a+=4096) assert(mec_erase_sector(a));
    check_erased();
    for(unsigned a=0;a<total;a+=256) if(!blank(backup+a,256)) assert(mec_write_page(a,backup+a));
    for(unsigned a=0;a<total;a+=256) {
        assert(mec_read_page(a,page)); assert(!memcmp(page,backup+a,256));
    }
    assert(erases && programs); outside_unchanged();
}
int main(int argc,char **argv) {
    assert(argc>=2); const char *test=argv[1];
    if(!strcmp(test,"second") || !strcmp(test,"ambiguous")) {
        capacity=64*1024*1024; chip_base=32*1024*1024; loc[0]+=chip_base; loc[1]+=chip_base;
    }
    if(!strcmp(test,"relocated")) { loc[0]=0x1100000; loc[1]=0x1c00000; }
    if(!strcmp(test,"unaligned")) { loc[0]=0x1300; loc[1]=0xc0700; }
    if(!strcmp(test,"different_sizes")) { payload_length[0]=8192; payload_length[1]=0x20000; }
    if(!strcmp(test,"gap")) { payload_offset[0]=0x2100; payload_length[0]=8192; }
    if(!strcmp(test,"large_gap")) { payload_offset[0]=0x1100000; payload_length[0]=8192; image_count=1; }
    if(!strcmp(test,"single") || !strcmp(test,"duplicate")) image_count=1;
    memset(flash,0xa5,capacity); images(chip_base);
    if(!strcmp(test,"ambiguous")) images(0);
    regs[6]=0x4000000a; regs[7]=0x345000; regs[9]=0x119000; regs[11]=1;
    regs[12]=capacity-1; regs[13]=32*1024*1024; regs[14]=1u<<12;
    regs[19]=regs[23]=0x05357506; regs[20]=regs[24]=0x02d85220; regs[21]=regs[25]=0x3500a50b;
    for(unsigned i=0;i<16;i++) original_ram[i]=ram[i]=0x77889900+i;
    if(!strcmp(test,"badtag")) { flash[3]^=1; image_count=1; indexes[0]=1; }
    if(!strcmp(test,"single") || !strcmp(test,"large_gap")) memset(flash+4,255,4);
    if(!strcmp(test,"duplicate")) tag(flash+4,loc[0]);
    if(!strcmp(test,"flashmap")) tag(flash+8,0x100000);
    if(!strcmp(test,"overlap")) tag(flash+4,0x2000);
    if(!strcmp(test,"outofrange")) tag(flash+4,capacity);
    if(!strcmp(test,"badheader")) flash[loc[1]+16]=1;
    if(!strcmp(test,"unknown")) flash[loc[0]+0x520]='X';
    if(!strcmp(test,"vector")) flash[loc[0]+0xc4]^=2;
    if(!strcmp(test,"encrypted")) flash[loc[0]+6]=128;
    if(!strcmp(test,"blank") || !strcmp(test,"unknownblank")) {
        memset(flash+loc[0],255,0x40000); memset(flash+loc[1],255,0x40000);
        if(!strcmp(test,"unknownblank")) tag(flash,0x2000);
    }
    if(!strcmp(test,"oneblank")) { memset(flash+loc[0],255,0x40000); image_count=1; indexes[0]=1; }
    if(!strcmp(test,"entrybusy")) regs[17]=1;
    if(!strcmp(test,"pending")) regs[10]=1;
    if(!strcmp(test,"geometry")) regs[12]=0xffffffff;
    if(!strcmp(test,"readonly")) regs[20]&=0xffffff00;
    if(!strcmp(test,"badid")) soc=0x00233401;
    if(!strcmp(test,"denied_entry")) hw_error=16;
    expected_backup(); memcpy(original,flash,capacity);
    if(!strcmp(test,"header_update")) backup[64]=0xa5;
    mec_identity id;
    if(!mec_open_auto1503(3,2,&id)) {
        assert(!opened && !programs && !erases);
        printf("OPEN_ERROR %s\n",mec_error()); return 0;
    }
    assert(id.saf && id.count==image_count && id.size==total && id.capacity==capacity);
    for(unsigned i=0;i<image_count;i++) assert(id.bank[i]==loc[indexes[i]] && id.image[i].span==spans[i]);
    uint8_t page[256];
    bool mutated=false, failed=false;
    if(!strcmp(test,"normal") || !strcmp(test,"second") || !strcmp(test,"relocated") ||
       !strcmp(test,"unaligned") || !strcmp(test,"different_sizes") || !strcmp(test,"gap") ||
       !strcmp(test,"large_gap") || !strcmp(test,"header_update") || !strcmp(test,"single") ||
       !strcmp(test,"duplicate") || !strcmp(test,"encrypted") || !strcmp(test,"unknown") ||
       !strcmp(test,"vector") || !strcmp(test,"flashmap") || !strcmp(test,"badtag") || !strcmp(test,"oneblank")) {
        roundtrip(); mutated=true; puts("ROUNDTRIP_OUTSIDE_IMAGES_UNCHANGED");
    } else if(!strcmp(test,"read")) {
        unsigned before=reads;
        for(unsigned a=0;a<total;a+=256) { assert(mec_read_page(a,page)); assert(!memcmp(page,backup+a,256)); }
        assert(reads-before<=total && !programs && !erases); puts("READ_ONCE");
    } else if(!strcmp(test,"recovery") || !strcmp(test,"interrupted")) {
        for(unsigned a=0;a<total;a+=4096) assert(mec_erase_sector(a));
        check_erased();
        if(!strcmp(test,"interrupted")) assert(mec_write_page(0,backup));
        assert(mec_close() && !opened && (core&2) && !(wdt&1));
        assert(mec_open_auto1503(3,2,&id));
        for(unsigned a=0;a<total;a+=256) if(!blank(backup+a,256)) assert(mec_write_page(a,backup+a));
        for(unsigned a=0;a<total;a+=256) { assert(mec_read_page(a,page)); assert(!memcmp(page,backup+a,256)); }
        outside_unchanged(); mutated=true; puts("ERASE_REOPEN_RESTORE");
    } else if(!strcmp(test,"parser")) {
        char close[]="MECCLOSE", open[]="@12345678 MEC3OPEN 3 2", cap[]="CAPS";
        usb_command(close); usb_command(open); usb_command(cap);
        for(int i=2;i<argc;i++) { char cmd[600]; snprintf(cmd,sizeof cmd,"%s",argv[i]); usb_command(cmd); }
        failed=!mec_check();
    } else if(!strcmp(test,"expiry")) { now+=31000000; mec_tick(); assert(!opened); puts("EXPIRED"); }
    else {
        if(!strcmp(test,"config")) regs[14]^=1;
        if(!strcmp(test,"layout")) flash[3]^=1;
        if(!strcmp(test,"reset")) core|=1u<<25;
        if(!strcmp(test,"identity")) soc++;
        if(!strcmp(test,"denied")) hw_error=16;
        if(!strcmp(test,"hwtimeout")) hw_error=4;
        if(!strcmp(test,"hwerror")) hw_error=256;
        if(!strcmp(test,"timeout")) timeout=true;
        if(!strcmp(test,"busy")) regs[17]=1;
        if(!strcmp(test,"io")) io_fault=true;
        if(!strcmp(test,"eraseverify")) ignore_erase=true;
        if(!strcmp(test,"writeverify")) {
            assert(mec_erase_sector(0)); corrupt_write=true; assert(!mec_write_page(0,backup));
        } else assert(!mec_erase_sector(!strcmp(test,"bounds")?total:0));
        puts(mec_error()); failed=true;
        assert(!mec_read_page(0,page)); /* failures latch, no command replay */
    }
    bool okay=mec_close();
    assert(!opened);
    if(strcmp(test,"io") && strcmp(test,"busy") && strcmp(test,"timeout")) {
        assert(okay && !memcmp(ram,original_ram,sizeof ram));
        assert(regs[6]==0x4000000a && regs[7]==0x345000 && regs[9]==0x119000 && regs[11]==1);
    }
    if(mutated || failed) assert((core&2) && !(wdt&1));
    else assert(core==0 && wdt==0x201);
    printf("CLOSE=%u RELEASED=%u HALTED=%u WDT=%u\n",okay,!opened,!!(core&2),wdt&1);
    return 0;
}
