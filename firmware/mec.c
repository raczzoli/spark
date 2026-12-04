/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Microchip DS00003427F, DS00002206H, DS00003583F, DS20005397F.
 * Original SWD/QMSPI implementation; no target RAM loader or external tools.
 * Uses the board's existing SPI pin routing. No OTP, reset or protection writes.
 */
#include <string.h>
#include "mec.h"
#include "swd.h"
#include "pico/stdlib.h"
#define DHCSR 0xe000edf0u
#define CPUID 0xe000ed00u
#define CHIP 0x400fff00u
#define SLEEP4 0x40080140u
#define SAF_MISC 0x40008038u
#define HALTED (1u << 17)
#define RESET_SEEN (1u << 25)
#define MODE 0u
#define CTRL 4u
#define EXE 8u
#define STATUS 0x10u
#define COUNTS 0x14u
#define INTEN 0x18u
#define TX 0x20u
#define RX 0x24u
#define DONE 1u
#define ERRORS 0x1cu
#define ACTIVE (1u << 16)
#define CLOSE 0x200u
typedef struct {
    const char *name;
    uint16_t device;
    uint8_t sub[4];
    uint8_t cs_count;
    bool legacy;
} profile;
static const profile profiles[] = {
    {"MEC1501", 0x20, {0x33,0x34}, 1, false},
    {"MEC1503", 0x20, {0x14}, 1, false},
    {"MEC1507", 0x20, {0x73,0x74}, 1, false},
    {"MEC1515", 0x20, {0x15}, 1, false},
    {"MEC1521", 0x23, {0x33,0x34,0x35}, 2, false},
    {"MEC1523", 0x23, {0x14,0xb4}, 2, false},
    {"MEC1527", 0x23, {0x73,0x74}, 2, false},
    {"MEC1547", 0x25, {0x54}, 2, false},
    {"MEC1551", 0x2a, {0x44}, 2, false},
    {"MEC1701", 0x2d, {0x00}, 1, true},
    {"MEC1703", 0x2e, {0x00}, 1, true},
    {"MEC1704", 0x33, {0x00}, 1, true},
    {"MEC1705", 0x32, {0x00}, 1, true},
    {"MEC1721", 0x22, {0x24,0x27}, 2, false},
    {"MEC1723", 0x22, {0x34,0x37,0x44,0x66}, 2, false},
    {"MEC1724", 0x22, {0x94,0x97}, 2, false},
    {"MEC1725", 0x22, {0x57}, 2, false},
    {"MEC1727", 0x22, {0x74,0x77}, 2, false},
    {"MEC1728", 0x22, {0x94}, 2, false},
    {"MEC1743", 0x26, {0x34}, 2, false},
    {"MEC1753", 0x29, {0x34,0x67}, 2, false},
    {"MEC1753B", 0x2c, {0x34,0x67,0x84,0x87}, 2, false},
    {"MEC1757B", 0x2c, {0x77,0xa4}, 2, false},
    {"MEC1759B", 0x2c, {0xd7}, 2, false},
};
static const profile *selected;
static mec_identity identity;
static uint32_t base, wdt, saved_core, saved_wdt, saved_sleep;
static uint32_t saved_mode, saved_ctrl, saved_inten, mode;
static bool active, core_saved, wdt_saved, sleep_saved, regs_saved, faulted, modified;
static uint64_t touched;
static const char *error_text;
const char *mec_error(void) { return error_text ? error_text : swd_error(); }
static bool fail(const char *s) { error_text=s; return false; }
bool mec_active(void) { return active; }
static bool rd(unsigned reg, uint32_t *value) { return swd_read32(base+reg,value); }
static bool wr(unsigned reg, uint32_t value) { return swd_write32(base+reg,value); }
static bool chip_id(uint32_t *value) {
    if (!selected->legacy) {
        uint8_t b[4];
        for (unsigned i=0;i<4;i++) if (!swd_read8(CHIP+0x1c+i,&b[i])) return false;
        *value=(uint32_t)b[0]|((uint32_t)b[1]<<8)|((uint32_t)b[2]<<16)|((uint32_t)b[3]<<24);
        return true;
    }
    uint8_t device, revision;
    if (!swd_read8(CHIP+0x20,&device) || !swd_read8(CHIP+0x21,&revision)) return false;
    *value=((uint32_t)device<<16)|revision; return true;
}
static bool matches(uint32_t soc) {
    if ((soc>>16)!=selected->device || (soc&255)==255) return false;
    if (selected->legacy) return true;
    unsigned sub=(soc>>8)&255;
    for (unsigned i=0;i<4;i++) if (sub && sub==selected->sub[i]) return true;
    return false;
}
static bool ownership(void) {
    uint32_t saf;
    /* A halted CPU does not stop the autonomous eSPI SAF flash master. */
    if (!selected->legacy) {
        if (!swd_read32(SAF_MISC,&saf)) return false;
        if (saf & (1u<<12)) return fail("MEC_SAF_ACTIVE");
    }
    return true;
}
static bool state(void) {
    uint32_t core,soc,current_mode;
    if (!active || faulted) return fail("MEC_SESSION_INACTIVE");
    if (!swd_read32(DHCSR,&core) || !chip_id(&soc) || !rd(MODE,&current_mode)) return false;
    if (!(core&HALTED) || (core&RESET_SEEN)) return fail("MEC_SESSION_LOST");
    if (soc!=identity.soc) return fail("MEC_ID_CHANGED");
    if (current_mode!=mode) return fail("MEC_CONFIG_CHANGED");
    if (!ownership()) return false;
    touched=time_us_64(); return true;
}
/* One FIFO-sized transfer; CS stays asserted between command/address/data.
 * Direct mode, single SPI, no DMA, <=8 bytes avoids FIFO overflow/underflow. */
static bool transfer(const uint8_t *tx, uint8_t *rx, unsigned n, bool close) {
    if (!n || n>8 || (!!tx == !!rx)) return fail("MEC_TRANSFER");
    uint32_t control=(n<<17)|0x400u|(close?CLOSE:0)|(tx?4u:0x48u);
    if (!wr(STATUS,0xcc1fu) || !wr(CTRL,control)) return false;
    if (tx) {
        unsigned i=0;
        for (;i+4<=n;i+=4) {
            uint32_t word=(uint32_t)tx[i]|((uint32_t)tx[i+1]<<8)|((uint32_t)tx[i+2]<<16)|((uint32_t)tx[i+3]<<24);
            if (!wr(TX,word)) return false;
        }
        for (;i<n;i++) if (!swd_write8(base+TX,tx[i])) return false;
    }
    if (!wr(EXE,1)) return false;
    uint64_t end=time_us_64()+100000;
    uint32_t s;
    do {
        if (!rd(STATUS,&s)) return false;
        if (s&ERRORS) return fail("MEC_QMSPI_ERROR");
        if (s&DONE) break;
        if (time_us_64()>=end) return fail("MEC_QMSPI_TIMEOUT");
    } while (true);
    if (rx) {
        if (!rd(COUNTS,&s)) return false;
        if ((s>>16)!=n) return fail("MEC_QMSPI_RX_COUNT");
        unsigned i=0;
        for (;i+4<=n;i+=4) {
            if (!rd(RX,&s)) return false;
            for (unsigned j=0;j<4;j++) rx[i+j]=(uint8_t)(s>>(j*8));
        }
        for (;i<n;i++) if (!swd_read8(base+RX,&rx[i])) return false;
    }
    return true;
}
static bool command(uint8_t opcode, uint8_t *data, unsigned n) {
    if (!transfer(&opcode,NULL,1,n==0)) return false;
    return !n || transfer(NULL,data,n,true);
}
static bool flash_id(uint32_t *id) {
    uint8_t b[3]; if (!command(0x9f,b,3)) return false;
    *id=((uint32_t)b[0]<<16)|((uint32_t)b[1]<<8)|b[2]; return true;
}
static bool status(void) {
    if (!command(5,&identity.sr1,1)) return false;
    identity.sr2=identity.sr3=0;
    if (identity.jedec==0x620613) return true; /* SST has only status register 1. */
    return command(0x35,&identity.sr2,1) && command(0x15,&identity.sr3,1);
}
static bool ready(unsigned ms) {
    uint64_t end=time_us_64()+(uint64_t)ms*1000;
    do {
        if (!command(5,&identity.sr1,1)) return false;
        if (!(identity.sr1&1)) return true;
        sleep_us(100);
    } while (time_us_64()<end);
    return fail("MEC_FLASH_TIMEOUT");
}
static bool finish(bool okay) { if (!okay) faulted=true; return okay; }
static bool bounds(uint32_t addr, uint32_t length) {
    if (addr%length || length>identity.size || addr>identity.size-length)
        return fail("MEC_RANGE");
    return true;
}
bool mec_check(void) {
    error_text=NULL;
    uint32_t id;
    bool okay=state() && flash_id(&id);
    if (okay && id!=identity.jedec) okay=fail("MEC_FLASH_CHANGED");
    return finish(okay);
}
static bool writable(void) {
    if (!mec_check() || !status()) return false;
    if ((identity.sr1&0x1c) || (identity.sr2&0x40) || (identity.sr3&4))
        return fail("MEC_FLASH_PROTECTED");
    if ((identity.sr1&1) || (identity.sr2&0x80)) return fail("MEC_FLASH_BUSY");
    if (!command(6,NULL,0) || !command(5,&identity.sr1,1)) return false;
    return (identity.sr1&2) ? true : fail("MEC_WRITE_ENABLE");
}
static bool address(uint8_t opcode, uint32_t relative, bool close) {
    uint32_t a=identity.offset+relative;
    uint8_t bytes[4]={opcode,(uint8_t)(a>>16),(uint8_t)(a>>8),(uint8_t)a};
    return transfer(bytes,NULL,4,close);
}
static bool read_page(uint32_t addr, uint8_t *data) {
    if (!address(3,addr,false)) return false;
    for (unsigned i=0;i<MEC_PAGE_SIZE;i+=8)
        if (!transfer(NULL,data+i,8,i+8==MEC_PAGE_SIZE)) return false;
    return true;
}
bool mec_read_page(uint32_t addr, uint8_t *data) {
    error_text=NULL;
    return finish(bounds(addr,MEC_PAGE_SIZE) && state() && read_page(addr,data) && state());
}
bool mec_erase_sector(uint32_t addr) {
    error_text=NULL;
    if (!bounds(addr,MEC_SECTOR_SIZE) || !writable()) return finish(false);
    modified=true;
    if (!address(0x20,addr,true) || !ready(5000) || !state()) return finish(false);
    uint8_t page[MEC_PAGE_SIZE];
    for (unsigned p=0;p<MEC_SECTOR_SIZE;p+=MEC_PAGE_SIZE) {
        if (!read_page(addr+p,page)) return finish(false);
        for (unsigned i=0;i<MEC_PAGE_SIZE;i++) if (page[i]!=255)
            return finish(fail("MEC_ERASE_VERIFY"));
    }
    return finish(state());
}
bool mec_write_page(uint32_t addr, const uint8_t *data) {
    error_text=NULL;
    if (!bounds(addr,MEC_PAGE_SIZE) || !writable()) return finish(false);
    modified=true;
    if (!address(2,addr,false)) return finish(false);
    for (unsigned i=0;i<MEC_PAGE_SIZE;i+=8)
        if (!transfer(data+i,NULL,8,i+8==MEC_PAGE_SIZE)) return finish(false);
    uint8_t verify[MEC_PAGE_SIZE];
    if (!ready(1000) || !state() || !read_page(addr,verify)) return finish(false);
    if (memcmp(data,verify,MEC_PAGE_SIZE)) return finish(fail("MEC_WRITE_VERIFY"));
    return finish(state());
}
bool mec_close(void) {
    if (!selected) return true;
    bool okay=true;
    swd_set_deadline(1500);
    if (regs_saved) {
        /* Stop with CLOSE, then discard a partial FIFO; never replay data. */
        okay=wr(CTRL,CLOSE) && wr(EXE,2) && wr(EXE,4);
        if (okay) okay=command(4,NULL,0); /* disarm WEL */
        bool restored=wr(STATUS,0xcc1fu) && wr(MODE,saved_mode&~1u) && wr(CTRL,saved_ctrl) &&
                      wr(INTEN,saved_inten) && wr(MODE,saved_mode);
        okay=okay && restored;
    }
    if (sleep_saved) { bool r=swd_write32(SLEEP4,saved_sleep); okay=okay && r; }
    /* Never boot a partially erased image on timeout/disconnect. Keep watchdog
     * disabled as well as the CPU halted until the board is power-cycled. */
    if (wdt_saved && okay && !faulted && !modified) okay=swd_write32(wdt,saved_wdt);
    if (core_saved) {
        uint32_t control=(okay && !faulted && !modified) ? saved_core&0xf : 3;
        bool r=swd_write32(DHCSR,0xa05f0000|control); okay=okay && r;
    }
    swd_close(); swd_set_deadline(0);
    active=core_saved=wdt_saved=sleep_saved=regs_saved=faulted=modified=false;
    selected=NULL; return okay;
}
bool mec_open(const char *model, unsigned dio, unsigned clk, unsigned cs,
              uint32_t offset, uint32_t size, mec_identity *out) {
    error_text=NULL; memset(out,0,sizeof *out);
    if (selected) return fail("MEC_ALREADY_OPEN");
    for (unsigned i=0;i<sizeof profiles/sizeof profiles[0];i++)
        if (!strcmp(profiles[i].name,model)) selected=&profiles[i];
    if (!selected) return fail("MEC_MODEL");
    memset(&identity,0,sizeof identity);
    if (cs>=selected->cs_count || offset%4096 || size%4096 ||
        offset>=0x1000000u || size>0x1000000u || (!size && offset)) {
        selected=NULL; return fail("MEC_ARGUMENT");
    }
    base=selected->legacy ? 0x40005400u : 0x40070000u;
    wdt=selected->legacy ? 0x40000004u : 0x40000404u;
    if (!swd_open(dio,clk,&identity.dpidr)) goto failed;
    uint32_t value;
    if (!swd_read32(CPUID,&value) || !chip_id(&identity.soc)) goto failed;
    if ((value&0xff0ffff0)!=0x410fc240) { fail("MEC_CPU"); goto failed; }
    if (!matches(identity.soc)) { fail("MEC_MODEL_ID"); goto failed; }
    if (!ownership() || !swd_read32(DHCSR,&saved_core)) goto failed;
    core_saved=true;
    if (!swd_write32(DHCSR,0xa05f0003)) goto failed;
    uint64_t end=time_us_64()+500000;
    do {
        if (!swd_read32(DHCSR,&value)) goto failed;
        if (value&HALTED) break;
        if (time_us_64()>=end) { fail("MEC_HALT_TIMEOUT"); goto failed; }
    } while (true);
    if (!swd_read32(wdt,&saved_wdt)) goto failed;
    wdt_saved=true;
    if (!swd_write32(wdt,saved_wdt&~1u) || !swd_read32(wdt,&value)) goto failed;
    if (value&1) { fail("MEC_WATCHDOG"); goto failed; }
    if (!swd_read32(SLEEP4,&saved_sleep)) goto failed;
    sleep_saved=true;
    if (!swd_write32(SLEEP4,saved_sleep&~(1u<<8)) ||
        !rd(MODE,&saved_mode) || !rd(CTRL,&saved_ctrl) || !rd(INTEN,&saved_inten) ||
        !rd(STATUS,&value)) goto failed;
    if (value&ACTIVE) { fail("MEC_QMSPI_BUSY"); goto failed; }
    if (value&saved_inten&0xcc1fu) { fail("MEC_QMSPI_PENDING_IRQ"); goto failed; }
    if (!rd(COUNTS,&value)) goto failed;
    if (value) { fail("MEC_QMSPI_FIFO_BUSY"); goto failed; }
    regs_saved=true;
    /* 48 MHz / 48 = 1 MHz; also <=2 MHz with a 96 MHz peripheral clock.
     * Preserve board pin routing; select only the explicitly requested CS. */
    mode=(48u<<16)|(cs<<12)|1u;
    if (!wr(MODE,saved_mode&~1u) || !wr(INTEN,0) || !wr(EXE,4) || !wr(MODE,mode)) goto failed;
    if (!flash_id(&identity.jedec)) goto failed;
    if (identity.jedec==0x620613) identity.capacity=512*1024;
    else if (identity.jedec>=0xef4012 && identity.jedec<=0xef4018)
        identity.capacity=1u<<(identity.jedec&255);
    else { fail("MEC_FLASH_ID"); goto failed; }
    identity.cs=(uint8_t)cs; identity.offset=offset; identity.size=size?size:identity.capacity;
    if (identity.size>identity.capacity || offset>identity.capacity-identity.size) {
        fail("MEC_RANGE"); goto failed;
    }
    if (!status()) goto failed;
    if ((identity.sr1&1) || (identity.sr2&0x80)) { fail("MEC_FLASH_BUSY"); goto failed; }
    active=true;
    if (!state()) goto failed;
    *out=identity; return true;
failed:;
    const char *cause=mec_error(); *out=identity;
    /* Once hardware was touched, an incomplete entry must not resume a core
     * with partially restored configuration. Ordinary ID rejection is read-only. */
    if (core_saved) faulted=true;
    (void)mec_close(); error_text=cause; return false;
}
void mec_tick(void) {
    if (active && time_us_64()-touched>30000000) (void)mec_close();
}
