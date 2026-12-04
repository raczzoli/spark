/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Independent FIU/SPI-NOR target model. Runs production NPCX and USB code. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "npcx.h"
#include "swd.h"
#include "usb_commands.h"
#include "usb_output.h"
#include "i2c_bus.h"

static uint8_t flash[1024*1024], latch[256];
static uint32_t capacity, jedec, core=0, soc;
static uint8_t mux=0x12, freeze=0x80, ects=3, code, result, sr1, sr2;
static unsigned opcode, phase, data_count, cs_pin=1;
static uint32_t address;
static bool asserted, opened, wel, erased, npc_io_fault;
static uint64_t now;
static unsigned reads, programs, erases, status_writes, reg_writes, closes, resumed;
static const char *fault;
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
bool pd_command(char *cmd) { if(strncmp(cmd,"PD",2)) return false; usb_puts("PD_DISPATCH"); return true; }
bool smb_active(void) { return false; }
void smb_tick(void) {}
void smb_close(void) {}
bool smb_command(char *cmd) { if(strncmp(cmd,"SMB",3)) return false; usb_puts("SMB_DISPATCH"); return true; }
void bus_set_deadline(unsigned ms) { (void)ms; }
unsigned bus_timing(void) { return 5; }
const char *swd_error(void) { return "INJECTED_SWD_FAULT"; }
void swd_set_deadline(unsigned ms) { (void)ms; }
bool swd_open(unsigned data, unsigned clock, uint32_t *id) {
    assert(data!=clock); *id=0x2ba01477; opened=true; return true;
}
void swd_close(void) { opened=false; closes++; }
static void spi_finish(void) {
    if(opcode==6) { if(strcmp(fault,"wel")) wel=true; }
    else if(opcode==4) wel=false;
    else if(opcode==1 || opcode==0x50) status_writes++;
    else if(opcode==0x20 && phase==3 && wel) {
        assert(!(address%4096) && address<=capacity-4096);
        memset(flash+address,0xff,4096); erases++; wel=false; erased=true;
    } else if(opcode==2 && phase==3 && wel) {
        assert(data_count<=256 && address%256+data_count<=256 && address+data_count<=capacity);
        for(unsigned i=0;i<data_count;i++) flash[address+i]&=latch[i];
        programs++; wel=false;
    }
}
static void spi_byte(uint8_t byte) {
    if(!opcode) { opcode=byte; return; }
    if(opcode==2 || opcode==3 || opcode==0x20) {
        if(phase<3) { address=(address<<8)|byte; phase++; }
        else if(opcode==2) { assert(data_count<256); latch[data_count++]=byte; }
        else assert(0);
    } else assert(0);
}
static uint8_t spi_read(void) {
    if(opcode==0x9f) { unsigned i=data_count++; return (uint8_t)(jedec>>(16-8*(i%3))); }
    if(opcode==5) return sr1 | (wel?2:0) | (erased && !strcmp(fault,"busy") ? 1:0);
    if(opcode==0x35) return sr2;
    assert(opcode==3 && phase==3 && address<capacity);
    reads++;
    if(!strcmp(fault,"midreset") && reads==64) core=1u<<25;
    return flash[address++];
}
bool swd_read32(uint32_t addr, uint32_t *value) {
    if(npc_io_fault) return false;
    assert(opened);
    if(addr==0xe000ed00) { *value=!strcmp(fault,"cpu") ? 0x410fc230 : 0x410fc241; return true; }
    if(addr==0xe000edf0) { *value=core; core&=~(1u<<25); return true; }
    assert(0); return false;
}
bool swd_write32(uint32_t addr, uint32_t value) {
    if(npc_io_fault) return false;
    assert(opened && addr==0xe000edf0 && (value>>16)==0xa05f);
    reg_writes++;
    core=value&15;
    if(core&2) { if(strcmp(fault,"halt")) core|=1u<<17; }
    else resumed++;
    return true;
}
bool swd_read8(uint32_t addr, uint8_t *value) {
    if(npc_io_fault) return false;
    assert(opened);
    if(addr==0x400c1020) *value=(uint8_t)(soc>>16);
    else if(addr==0x400c101c) *value=(uint8_t)(soc>>8);
    else if(addr==0x400c1022) *value=(uint8_t)soc;
    else if(addr==0x400c3010) *value=mux;
    else if(addr==0x400c3078) *value=freeze;
    else if(addr==0x4002001f) *value=ects;
    else if(addr==0x4002001e) *value=!strcmp(fault,"uma") ? 0x80:0;
    else if(addr==0x4002001a) *value=result;
    else { fprintf(stderr,"read %08X\n",(unsigned)addr); assert(0); }
    return true;
}
bool swd_write8(uint32_t addr, uint8_t value) {
    if(npc_io_fault) return false;
    assert(opened); reg_writes++;
    if(addr==0x400c3010) { if(strcmp(fault,"config")) mux=value; }
    else if(addr==0x400c3078) freeze=value;
    else if(addr==0x4002001f) {
        bool low=!(value&(1u<<cs_pin));
        if(low && !asserted) { opcode=phase=data_count=address=0; }
        if(!low && asserted) spi_finish();
        asserted=low; ects=value;
    } else if(addr==0x40020016) code=value;
    else if(addr==0x4002001e) {
        assert(asserted && (value&0x80));
        assert(((value>>6)&1)==cs_pin);
        unsigned flags=value&0x3f;
        if(flags==0 || flags==0x20) spi_byte(code);
        else if(flags==0x11) result=spi_read();
        else assert(0);
    } else { fprintf(stderr,"write %08X\n",(unsigned)addr); assert(0); }
    return true;
}
int main(int argc, char **argv) {
    assert(argc>=6);
    const char *model=argv[1]; soc=(uint32_t)strtoul(argv[2],NULL,16);
    jedec=(uint32_t)strtoul(argv[3],NULL,16); fault=argv[4];
    capacity=(uint32_t)strtoul(argv[5],NULL,10);
    assert(capacity<=sizeof flash);
    cs_pin=!strcmp(model,"NPCX4M8F")?0:1;
    for(unsigned i=0;i<capacity;i++) flash[i]=(uint8_t)((i*17)^(i>>8));
    if(!strcmp(fault,"protected")) sr1=0x1c;
    if(!strcmp(fault,"cmp")) sr2=0x40;
    if(!strcmp(fault,"qe")) sr2=2;
    if(!strcmp(fault,"lock")) ects|=8;
    if(!strcmp(fault,"selected")) ects&=~(1u<<cs_pin);
    if(!strcmp(fault,"halted")) core=0x20003;
    npcx_identity id;
    if(!npcx_open(model,3,2,&id)) {
        printf("OPEN_ERROR %s SOC=%06X JEDEC=%06X WRITES=%u FLASH=%u RELEASED=%u\n",
            npcx_error(),(unsigned)id.soc,(unsigned)id.jedec,reg_writes,programs+erases,!opened);
        return 0;
    }
    assert(id.size==capacity && id.soc==soc && id.jedec==jedec);
    uint8_t page[256],readback[256];
    for(unsigned i=0;i<256;i++) page[i]=(uint8_t)(255-i);
    if(!strcmp(fault,"parser")) {
        for(int i=6;i<argc;i++) { char cmd[600]; snprintf(cmd,sizeof cmd,"%s",argv[i]); usb_command(cmd); }
    } else if(!strcmp(fault,"single_read") || !strcmp(fault,"halted")) {
        for(uint32_t a=0;a<capacity;a+=256) {
            assert(npcx_read_page(a,readback));
            assert(!memcmp(readback,flash+a,256));
        }
        assert(reads==capacity && !programs && !erases);
        puts("READ_ONCE_ASCENDING_NO_FLASH_WRITES");
    } else if(!strcmp(fault,"normal") || !strcmp(fault,"qe")) {
        uint32_t offsets[]={0,0x100,0x3ff00,0x40000,capacity-256};
        for(unsigned i=0;i<5;i++) {
            uint32_t a=offsets[i]; if(a>=capacity) continue;
            assert(npcx_erase_sector(a&~4095u));
            assert(npcx_write_page(a,page));
            assert(npcx_read_page(a,readback));
            assert(!memcmp(readback,page,256));
        }
        printf("ROUNDTRIP ERASES=%u PROGRAMS=%u READS=%u\n",erases,programs,reads);
        assert(sr2==(!strcmp(fault,"qe")?2:0));
    } else if(!strcmp(fault,"bounds")) {
        assert(!npcx_erase_sector(capacity) && !erases);
        assert(!npcx_write_page(1,page) && !programs);
        puts("BOUNDS_REJECTED");
    } else if(!strcmp(fault,"idchange")) {
        soc^=1; assert(!npcx_erase_sector(0) && !erases); puts(npcx_error());
    } else if(!strcmp(fault,"flashchange")) {
        jedec^=1; assert(!npcx_erase_sector(0) && !erases); puts(npcx_error());
    } else if(!strcmp(fault,"midreset")) {
        assert(!npcx_read_page(0,readback)); puts(npcx_error());
        assert(!npcx_erase_sector(0) && !erases); puts(npcx_error());
    } else if(!strcmp(fault,"io")) {
        npc_io_fault=true; assert(!npcx_write_page(0,page)); puts(npcx_error());
    } else if(!strcmp(fault,"expiry") || !strcmp(fault,"expiry_after_erase")) {
        if(!strcmp(fault,"expiry_after_erase")) assert(npcx_erase_sector(0));
        now+=31000000; npcx_tick(); assert(!npcx_active() && !opened); puts("EXPIRED_RELEASED");
    } else {
        assert(!npcx_erase_sector(0)); puts(npcx_error());
        assert(erases==(!strcmp(fault,"busy")?1u:0u));
        assert(!npcx_erase_sector(4096)); assert(erases<=1);
    }
    bool okay=npcx_close();
    assert(!opened && !npcx_active() && !status_writes);
    if(okay) assert(mux==0x12 && freeze==0x80 && ects==3);
    printf("CLOSE=%u RELEASED=1 SR_WRITES=%u HALTED=%u\n",okay,status_writes,!!(core&(1u<<17)));
    return 0;
}
