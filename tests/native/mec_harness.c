/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Independent QMSPI FIFO and serial NOR model, with the production USB router. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "mec.h"
#include "swd.h"
#include "usb_commands.h"
#include "usb_output.h"
#include "i2c_bus.h"
static uint8_t flash[64*1024*1024], tx[8],rx[8],page[256];
static unsigned ntx,nrx,irx,opcode,phase,ndata,reads,programs,erases,writes;
static uint32_t base,wdt_addr,soc,jedec,capacity,offset,size,address;
static uint32_t core,wdt=0x201,slp=0x1234,mode=0x10001,ctrl=0x400,ien=0,status;
static uint8_t sr1,sr2,sr3;
static bool opened,selected,wel,io_fault,legacy,after_open,auto1503;
static uint32_t bank2;
static uint64_t now;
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
void swd_close(void) { opened=false; }
static bool allowed(uint32_t a,unsigned n) {
    if(auto1503) return (a>=offset && a+n<=offset+0x40000) || (a>=bank2 && a+n<=bank2+0x40000);
    return a>=offset && a+n<=offset+size;
}
static unsigned address_bytes(void) { return auto1503 && capacity>0x1000000 ? 4 : 3; }
static void spi_end(void) {
    if(!selected) return;
    if(opcode==6) { if(strcmp(fault,"wel")) wel=true; }
    else if(opcode==4) wel=false;
    else if((opcode==0x20 || opcode==0x21) && phase==address_bytes() && wel) {
        assert(address%4096==0 && allowed(address,4096));
        if(strcmp(fault,"ignore_erase")) memset(flash+address,255,4096);
        erases++; wel=false;
    } else if((opcode==2 || opcode==0x12) && phase==address_bytes() && wel) {
        assert(ndata==256 && address%256==0 && allowed(address,ndata));
        for(unsigned i=0;i<ndata;i++) flash[address+i]&=page[i];
        if(!strcmp(fault,"corrupt_write")) flash[address+9]^=1;
        programs++; wel=false;
    }
    selected=false;
}
static void spi_out(uint8_t b) {
    if(!opcode) {
        assert(b==3 || b==2 || b==0x20 || b==0x13 || b==0x12 || b==0x21 || b==6 || b==4 || b==5 || b==0x9f || b==0x35 || b==0x15);
        if(b==3 || b==2 || b==0x20) assert(address_bytes()==3);
        if(b==0x13 || b==0x12 || b==0x21) assert(address_bytes()==4);
        opcode=b;
        if(jedec==0x620613) assert(b!=0x35 && b!=0x15);
        return;
    }
    if(opcode==2 || opcode==3 || opcode==0x20 || opcode==0x12 || opcode==0x13 || opcode==0x21) {
        if(phase<address_bytes()) { address=(address<<8)|b; phase++; }
        else { assert((opcode==2 || opcode==0x12) && ndata<256); page[ndata++]=b; }
    } else assert(0);
}
static uint8_t spi_in(void) {
    if(opcode==0x9f) { unsigned i=ndata++; return (uint8_t)(jedec>>(16-8*(i%3))); }
    if(opcode==5) return sr1|(wel?2:0)|(erases && !strcmp(fault,"busy")?1:0);
    if(opcode==0x35) return sr2;
    if(opcode==0x15) return sr3;
    assert((opcode==3 || opcode==0x13) && phase==address_bytes() && address<capacity);
    reads++; return flash[address++];
}
static void execute(void) {
    assert(mode&1);
    assert((ctrl&0x101b3)==0); /* no DMA, descriptors or dual/quad */
    assert(((ctrl>>10)&3)==1); /* byte units */
    unsigned n=ctrl>>17;
    assert(n && n<=8 && irx==nrx);
    if(!selected) { selected=true; opcode=phase=address=ndata=0; }
    unsigned txmode=(ctrl>>2)&3;
    if(txmode==1) {
        assert(ntx==n && !(ctrl&0x40));
        for(unsigned i=0;i<n;i++) spi_out(tx[i]);
    } else {
        assert(txmode==2 && (ctrl&0x40) && ntx==0);
        nrx=n; irx=0;
        for(unsigned i=0;i<n;i++) rx[i]=spi_in();
    }
    ntx=0;
    if(ctrl&0x200) spi_end();
    status=1;
    if(!strcmp(fault,"qtimeout")) status=0;
    if(!strcmp(fault,"qerror")) status=4;
}
bool swd_read32(uint32_t a, uint32_t *v) {
    if(!opened || io_fault) return false;
    if(a==0xe000ed00) *v=!strcmp(fault,"cpu")?0x410fc230:0x410fc241;
    else if(a==0xe000edf0) *v=core|((after_open && !strcmp(fault,"midreset"))?(1u<<25):0);
    else if(a==0x400fff1c) { assert(!legacy); *v=soc; }
    else if(a==wdt_addr) *v=wdt;
    else if(a==0x40080140) *v=slp;
    else if(a==0x40008038) { assert(!legacy); *v=!strcmp(fault,"saf")?1u<<12:0; }
    else if(a==base+0x24) {
        assert(nrx-irx>=4); *v=0;
        for(unsigned i=0;i<4;i++) *v|=(uint32_t)rx[irx++]<<(8*i);
    }
    else if(a==base) *v=mode;
    else if(a==base+4) *v=ctrl;
    else if(a==base+0x18) *v=ien;
    else if(a==base+0x10) *v=status|((irx==nrx)?1u<<13:0)|(!strcmp(fault,"controller_busy")?1u<<16:0);
    else if(a==base+0x14) {
        unsigned count=nrx-irx;
        if(count && !strcmp(fault,"rxcount")) count--;
        *v=!strcmp(fault,"fifo_busy")?1:ntx+(count<<16);
    }
    else { fprintf(stderr,"Unexpected read %08X\n",(unsigned)a); assert(0); }
    return true;
}
bool swd_write32(uint32_t a,uint32_t v) {
    if(!opened || io_fault) return false;
    writes++;
    if(a==0xe000edf0) {
        assert(v>>16==0xa05f);
        core=(v&15)|((v&2) && strcmp(fault,"halt")?1u<<17:0);
    } else if(a==wdt_addr) { if(strcmp(fault,"watchdog")) wdt=v; }
    else if(a==0x40080140) slp=v;
    else if(a==base+0x20) {
        assert(ntx<=4);
        for(unsigned i=0;i<4;i++) tx[ntx++]=(uint8_t)(v>>(i*8));
    }
    else if(a==base) mode=v;
    else if(a==base+4) ctrl=v;
    else if(a==base+0x18) ien=v;
    else if(a==base+0x10) status&=~v;
    else if(a==base+8) {
        if(v==1) execute();
        else if(v==2) { if(ctrl&0x200) spi_end(); }
        else if(v==4) ntx=nrx=irx=0;
        else assert(0);
    } else { fprintf(stderr,"Unexpected write %08X\n",(unsigned)a); assert(0); }
    return true;
}
bool swd_read8(uint32_t a,uint8_t *v) {
    if(!opened || io_fault) return false;
    if(a>=0x400fff1c && a<=0x400fff1f) { assert(!legacy); *v=(uint8_t)(soc>>((a-0x400fff1c)*8)); }
    else if(a==0x400fff20) { assert(legacy); *v=(uint8_t)(soc>>16); }
    else if(a==0x400fff21) { assert(legacy); *v=(uint8_t)soc; }
    else { assert(a==base+0x24 && irx<nrx); *v=rx[irx++]; }
    return true;
}
bool swd_write8(uint32_t a,uint8_t v) {
    if(!opened || io_fault) return false;
    assert(a==base+0x20 && ntx<8); tx[ntx++]=v; return true;
}
static void put32(uint8_t *p,uint32_t v) { for(unsigned i=0;i<4;i++) p[i]=(uint8_t)(v>>(i*8)); }
static void make_auto_image(void) {
    bank2=offset+0xbf000;
    for(unsigned i=0;i<3;i++) {
        uint8_t *p=flash+i*4; put32(p,(i==0?offset:i==1?bank2:0)>>8);
        unsigned c=0;
        for(unsigned j=0;j<3;j++) {
            c^=p[j]; for(unsigned k=0;k<8;k++) c=((c<<1)^((c&128)?7:0))&255;
        }
        p[3]=(uint8_t)(c^0x55);
    }
    for(unsigned i=0;i<2;i++) {
        uint8_t *p=flash+(i?bank2:offset);
        memset(p,0,0xc0); memcpy(p,"PHCM\x01",5);
        put32(p+8,0xe0000); put32(p+12,0xe05a5); put32(p+16,0xe00); put32(p+20,0xc0);
        put32(p+0xc0,0x120000); put32(p+0xc4,0xe05a5); memcpy(p+0x520,"N32HT53W",8);
    }
}
int main(int argc,char **argv) {
    assert(argc>=9);
    const char *model=argv[1]; soc=(uint32_t)strtoul(argv[2],NULL,16);
    jedec=(uint32_t)strtoul(argv[3],NULL,16); fault=argv[4];
    auto1503=!strcmp(fault,"auto1503");
    capacity=(uint32_t)strtoul(argv[5],NULL,10); offset=(uint32_t)strtoul(argv[6],NULL,10);
    size=(uint32_t)strtoul(argv[7],NULL,10); unsigned cs=(unsigned)strtoul(argv[8],NULL,10);
    legacy=!strncmp(model,"MEC170",6); base=legacy?0x40005400:0x40070000;
    wdt_addr=legacy?0x40000004:0x40000404;
    assert(capacity<=sizeof flash);
    for(unsigned i=0;i<capacity;i++) flash[i]=(uint8_t)((i*17)^(i>>8));
    if(auto1503) make_auto_image();
    if(!strcmp(fault,"protected")) sr1=0x1c;
    if(!strcmp(fault,"busy_entry")) sr1=1;
    if(!strcmp(fault,"pending_irq")) { status=1; ien=1; }
    if(!strcmp(fault,"cmp")) sr2=0x40;
    if(!strcmp(fault,"wps")) sr3=4;
    if(!strcmp(fault,"halted")) core=0x20003;
    mec_identity id;
    if(!(auto1503 ? mec_open_auto1503(3,2,&id) : mec_open(model,3,2,cs,offset,size,&id))) {
        printf("OPEN_ERROR %s WRITES=%u FLASH=%u RELEASED=%u\n",mec_error(),writes,programs+erases,!opened);
        return 0;
    }
    after_open=true; size=id.size;
    assert(id.capacity==capacity && id.offset==offset && id.cs==cs && id.soc==soc);
    uint8_t data[256],back[256];
    for(unsigned i=0;i<256;i++) data[i]=(uint8_t)(255-i);
    if(auto1503) {
        assert(!id.saf && id.bank[0]==offset && id.bank[1]==bank2 && id.writable && id.size==0x72000);
        const uint32_t addresses[]={0x1000,0x38000,0x3a000,0x71000};
        for(unsigned i=0;i<4;i++) {
            uint32_t a=addresses[i];
            assert(mec_erase_sector(a) && mec_write_page(a,data));
            assert(mec_read_page(a,back) && !memcmp(back,data,256));
        }
        for(unsigned a=12;a<capacity;a++) if(!allowed(a,1)) assert(flash[a]==(uint8_t)((a*17)^(a>>8)));
        puts("AUTO_SPI_ROUNDTRIP_OUTSIDE_IMAGES_UNCHANGED");
    } else if(!strcmp(fault,"parser")) {
        for(int i=9;i<argc;i++) { char cmd[600]; snprintf(cmd,sizeof cmd,"%s",argv[i]); usb_command(cmd); }
    } else if(!strcmp(fault,"single_read") || !strcmp(fault,"halted")) {
        for(uint32_t a=0;a<size;a+=256) { assert(mec_read_page(a,back)); assert(!memcmp(back,flash+offset+a,256)); }
        assert(reads==size && !programs && !erases); puts("READ_ONCE_NO_WRITES");
    } else if(!strcmp(fault,"normal")) {
        uint32_t addresses[]={0,4096,size-4096};
        for(unsigned i=0;i<3;i++) {
            uint32_t a=addresses[i]; if(a>=size) continue;
            assert(mec_erase_sector(a)); assert(mec_write_page(a,data));
            assert(mec_read_page(a,back)); assert(!memcmp(back,data,256));
        }
        for(unsigned i=0;i<offset;i++) assert(flash[i]==(uint8_t)((i*17)^(i>>8)));
        for(unsigned i=offset+size;i<capacity;i++) assert(flash[i]==(uint8_t)((i*17)^(i>>8)));
        puts("ROUNDTRIP_OUTSIDE_REGION_UNCHANGED");
    } else if(!strcmp(fault,"bounds")) {
        assert(!mec_erase_sector(size)); assert(!mec_write_page(1,data)); assert(!erases && !programs);
        puts("BOUNDS_REJECTED");
    } else if(!strcmp(fault,"expiry") || !strcmp(fault,"expiry_after_erase")) {
        if(!strcmp(fault,"expiry_after_erase")) assert(mec_erase_sector(0));
        now+=31000000; mec_tick(); assert(!opened && !mec_active()); puts("EXPIRED_RELEASED");
    } else if(!strcmp(fault,"corrupt_write")) {
        assert(mec_erase_sector(0)); assert(!mec_write_page(0,data)); puts(mec_error());
    } else {
        if(!strcmp(fault,"io")) io_fault=true;
        if(!strcmp(fault,"idchange")) soc^=1;
        if(!strcmp(fault,"flashchange")) jedec^=1;
        if(!strcmp(fault,"configchange")) mode^=0x10000;
        assert(!mec_erase_sector(0)); puts(mec_error());
        unsigned old=erases; assert(!mec_erase_sector(4096)); assert(erases==old);
    }
    bool okay=mec_close();
    assert(!opened && !mec_active());
    if(okay) assert(slp==0x1234 && mode==0x10001 && ctrl==0x400 && ien==0);
    printf("CLOSE=%u RELEASED=1 HALTED=%u WDT=%u\n",okay,!!(core&(1u<<17)),wdt&1);
    return 0;
}
