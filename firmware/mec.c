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
/* MEC1503: ROM-declared images, independent of the legacy raw-region API.
 * Portal register definitions: Microchip MEC15xx_DFP 1.5.204, MEC1503H_L1_*.PIC.
 * No flash configuration/protection, OTP or pinmux registers are overwritten. */
#define SAF_BASE 0x40008000u
#define SCRATCH 0x0011ffc0u
static bool request_auto, automatic, portal, regions_ready, scratch_saved, portal_saved;
static uint32_t banks[2], tag_base, scratch[16], portal_regs[4], saf_config[9];
static const unsigned saf_offsets[9]={0x30,0x34,0x38,0x4c,0x50,0x54,0x5c,0x60,0x64};
static uint8_t tags[12];
static bool saf_state(void);
static bool saf_transfer(unsigned op, uint32_t addr, uint8_t *data, unsigned n);
static bool read_physical(uint32_t addr, uint8_t *data);
static bool detect_images(void);
static bool auto_erase(uint32_t addr);
static bool auto_write(uint32_t addr, const uint8_t *data);
static unsigned image_index(uint32_t *addr) {
    if (identity.count==2 && *addr>=identity.image[0].span) {
        *addr-=identity.image[0].span; return 1;
    }
    return 0;
}
static uint32_t physical(uint32_t addr) {
    if (regions_ready) { unsigned i=image_index(&addr); return banks[i]+addr; }
    return identity.offset+addr;
}
const char *mec_error(void) { return error_text ? error_text : swd_error(); }
static bool fail(const char *s) { error_text=s; return false; }
bool mec_active(void) { return active; }
bool mec_auto_active(void) { return active && automatic; }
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
        if (saf & (1u<<12)) {
            if (portal) return saf_state();
            return fail("MEC_SAF_ACTIVE");
        }
        if (portal) return fail("MEC_CONFIG_CHANGED");
    }
    return true;
}
static bool state(void) {
    uint32_t core,soc,current_mode;
    if (!active || faulted) return fail("MEC_SESSION_INACTIVE");
    if (!swd_read32(DHCSR,&core) || !chip_id(&soc)) return false;
    if (!(core&HALTED) || (core&RESET_SEEN)) return fail("MEC_SESSION_LOST");
    if (soc!=identity.soc) return fail("MEC_ID_CHANGED");
    if (!portal) {
        if (!rd(MODE,&current_mode)) return false;
        if (current_mode!=mode) return fail("MEC_CONFIG_CHANGED");
    }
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
    bool okay=state();
    if (okay && !portal) {
        okay=flash_id(&id);
        if (okay && id!=identity.jedec) okay=fail("MEC_FLASH_CHANGED");
    }
    if (okay && automatic) {
        uint8_t page[256];
        okay=read_physical(tag_base,page);
        if (okay && memcmp(page,tags,sizeof tags)) okay=fail("MEC_LAYOUT_CHANGED");
    }
    return finish(okay);
}
static bool arm_write(void) {
    if (portal) return identity.writable || fail("MEC_FLASH_PROTECTED");
    if (!status()) return false;
    if ((identity.sr1&0x1c) || (identity.sr2&0x40) || (identity.sr3&4))
        return fail("MEC_FLASH_PROTECTED");
    if ((identity.sr1&1) || (identity.sr2&0x80)) return fail("MEC_FLASH_BUSY");
    if (!command(6,NULL,0) || !command(5,&identity.sr1,1)) return false;
    return (identity.sr1&2) ? true : fail("MEC_WRITE_ENABLE");
}
static bool writable(void) { return mec_check() && arm_write(); }
static bool flash_address(uint8_t opcode, uint32_t a, bool close) {
    if (automatic && identity.capacity>0x1000000u) {
        uint8_t op=opcode==3 ? 0x13 : opcode==2 ? 0x12 : 0x21;
        uint8_t bytes[5]={op,(uint8_t)(a>>24),(uint8_t)(a>>16),(uint8_t)(a>>8),(uint8_t)a};
        return transfer(bytes,NULL,5,close);
    }
    uint8_t bytes[4]={opcode,(uint8_t)(a>>16),(uint8_t)(a>>8),(uint8_t)a};
    return transfer(bytes,NULL,4,close);
}
static bool address(uint8_t opcode, uint32_t relative, bool close) {
    return flash_address(opcode,physical(relative),close);
}
static bool read_page(uint32_t addr, uint8_t *data) {
    if (portal) {
        for (unsigned i=0;i<256;i+=64)
            if (!saf_transfer(0,physical(addr)+i,data+i,64)) return false;
        return true;
    }
    if (!address(3,addr,false)) return false;
    for (unsigned i=0;i<MEC_PAGE_SIZE;i+=8)
        if (!transfer(NULL,data+i,8,i+8==MEC_PAGE_SIZE)) return false;
    return true;
}
bool mec_read_page(uint32_t addr, uint8_t *data) {
    error_text=NULL;
    if (!bounds(addr,MEC_PAGE_SIZE) || !state()) return finish(false);
    if (!automatic) return finish(read_page(addr,data) && state());
    uint32_t rel=addr; unsigned i=image_index(&rel);
    const mec_image *im=&identity.image[i];
    bool needed=false;
    for (unsigned j=0;j<256;j++) if (mec_image_owns(im,rel+j)) needed=true;
    if (needed && !read_physical(banks[i]+rel,data)) return finish(false);
    for (unsigned j=0;j<256;j++) if (!mec_image_owns(im,rel+j)) data[j]=255;
    return finish(state());
}
bool mec_erase_sector(uint32_t addr) {
    error_text=NULL;
    if (!bounds(addr,MEC_SECTOR_SIZE) || !writable()) return finish(false);
    if (automatic) return finish(auto_erase(addr) && state());
    modified=true;
    if (portal) {
        if (!saf_transfer(2,physical(addr),NULL,0)) return finish(false);
    } else if (!address(0x20,addr,true) || !ready(5000)) return finish(false);
    if (!state()) return finish(false);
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
    if (automatic) return finish(auto_write(addr,data) && state());
    modified=true;
    if (portal) {
        uint8_t chunk[64];
        for (unsigned i=0;i<256;i+=64) {
            memcpy(chunk,data+i,64);
            if (!saf_transfer(1,physical(addr)+i,chunk,64)) return finish(false);
        }
    } else {
        if (!address(2,addr,false)) return finish(false);
        for (unsigned i=0;i<MEC_PAGE_SIZE;i+=8)
            if (!transfer(data+i,NULL,8,i+8==MEC_PAGE_SIZE)) return finish(false);
        if (!ready(1000)) return finish(false);
    }
    uint8_t verify[MEC_PAGE_SIZE];
    if (!state() || !read_page(addr,verify)) return finish(false);
    if (memcmp(data,verify,MEC_PAGE_SIZE)) return finish(fail("MEC_WRITE_VERIFY"));
    return finish(state());
}
bool mec_close(void) {
    if (!selected) return true;
    bool okay=true;
    swd_set_deadline(1500);
    if (portal_saved || scratch_saved) {
        /* Never restore an SRAM buffer while an outstanding controller DMA
         * could still access it. On failure keep the core/watchdog stopped. */
        uint32_t busy=1; uint64_t end=time_us_64()+1000000;
        do {
            if (!swd_read32(SAF_BASE+0x44,&busy)) { okay=false; break; }
        } while ((busy&1) && time_us_64()<end);
        if (busy&1) okay=false;
        if (okay && scratch_saved) {
            for (unsigned i=0;i<16;i++)
                if (!swd_write32(SCRATCH+4*i,scratch[i])) { okay=false; break; }
        }
        if (okay && portal_saved) {
            okay=swd_write32(SAF_BASE+0x28,0x1ff) &&
                 swd_write32(SAF_BASE+0x18,portal_regs[0]) &&
                 swd_write32(SAF_BASE+0x1c,portal_regs[1]) &&
                 swd_write32(SAF_BASE+0x24,portal_regs[2]) &&
                 swd_write32(SAF_BASE+0x2c,portal_regs[3]);
        }
    }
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
    automatic=portal=regions_ready=scratch_saved=portal_saved=false;
    selected=NULL; return okay;
}

static bool identify_target(void) {
    uint32_t value;
    if (!swd_read32(CPUID,&value) || !chip_id(&identity.soc)) return false;
    if ((value&0xff0ffff0)!=0x410fc240) return fail("MEC_CPU");
    if (!matches(identity.soc)) return fail("MEC_MODEL_ID");
    if (automatic) {
        if (!swd_read32(SAF_MISC,&value)) return false;
        portal=!!(value&(1u<<12));
        if (portal) {
            for (unsigned i=0;i<9;i++)
                if (!swd_read32(SAF_BASE+saf_offsets[i],&saf_config[i])) return false;
        }
    }
    return true;
}

static bool halt_target(void) {
    uint32_t value;
    if (!ownership() || !swd_read32(DHCSR,&saved_core)) return false;
    core_saved=true;
    if (!swd_write32(DHCSR,0xa05f0003)) return false;
    uint64_t end=time_us_64()+500000;
    do {
        if (!swd_read32(DHCSR,&value)) return false;
        if (value&HALTED) break;
        if (time_us_64()>=end) return fail("MEC_HALT_TIMEOUT");
    } while (true);
    if (!swd_read32(wdt,&saved_wdt)) return false;
    wdt_saved=true;
    if (!swd_write32(wdt,saved_wdt&~1u) || !swd_read32(wdt,&value)) return false;
    if (value&1) return fail("MEC_WATCHDOG");
    return true;
}

static bool open_saf_portal(void) {
    uint32_t value;
    if (saf_config[0]>=0x8000000u || saf_config[0]<0xfffffu ||
        ((saf_config[0]+1)&4095u) || !saf_config[1] || (saf_config[1]&4095u)) {
        return fail("MEC_SAF_GEOMETRY");
    }
    identity.capacity=saf_config[0]+1;
    identity.size=identity.capacity;
    if (!swd_read32(SAF_BASE+0x44,&value)) return false;
    if (value&1) return fail("MEC_SAF_BUSY");
    if (!swd_read32(SAF_BASE+0x18,&portal_regs[0]) ||
        !swd_read32(SAF_BASE+0x1c,&portal_regs[1]) ||
        !swd_read32(SAF_BASE+0x24,&portal_regs[2]) ||
        !swd_read32(SAF_BASE+0x2c,&portal_regs[3]) ||
        !swd_read32(SAF_BASE+0x28,&value)) return false;
    if ((value&1) && (portal_regs[3]&1)) return fail("MEC_SAF_PENDING_IRQ");
    for (unsigned i=0;i<16;i++) if (!swd_read32(SCRATCH+i*4,&scratch[i])) return false;
    scratch_saved=portal_saved=true;
    if (!swd_write32(SAF_BASE+0x2c,0)) return false;
    active=true;
    return detect_images() && state();
}

static bool open_qmspi(unsigned cs, uint32_t offset, uint32_t size) {
    uint32_t value;
    if (!swd_read32(SLEEP4,&saved_sleep)) return false;
    sleep_saved=true;
    if (!swd_write32(SLEEP4,saved_sleep&~(1u<<8)) ||
        !rd(MODE,&saved_mode) || !rd(CTRL,&saved_ctrl) || !rd(INTEN,&saved_inten) ||
        !rd(STATUS,&value)) return false;
    if (value&ACTIVE) return fail("MEC_QMSPI_BUSY");
    if (value&saved_inten&0xcc1fu) return fail("MEC_QMSPI_PENDING_IRQ");
    if (!rd(COUNTS,&value)) return false;
    if (value) return fail("MEC_QMSPI_FIFO_BUSY");
    regs_saved=true;
    /* 48 MHz / 48 = 1 MHz; also <=2 MHz with a 96 MHz peripheral clock.
     * Preserve board pin routing; select only the explicitly requested CS. */
    mode=(48u<<16)|(cs<<12)|1u;
    if (!wr(MODE,saved_mode&~1u) || !wr(INTEN,0) || !wr(EXE,4) || !wr(MODE,mode)) return false;
    if (!flash_id(&identity.jedec)) return false;
    if (identity.jedec==0x620613) identity.capacity=512*1024;
    else if (identity.jedec>=0xef4012 && identity.jedec<=0xef4018)
        identity.capacity=1u<<(identity.jedec&255);
    else if (automatic && (identity.jedec==0xef4019 || identity.jedec==0xef4020))
        identity.capacity=identity.jedec==0xef4019 ? 0x2000000u : 0x4000000u;
    else return fail("MEC_FLASH_ID");
    identity.cs=(uint8_t)cs; identity.offset=offset; identity.size=size?size:identity.capacity;
    if (identity.size>identity.capacity || offset>identity.capacity-identity.size) {
        return fail("MEC_RANGE");
    }
    if (!status()) return false;
    if ((identity.sr1&1) || (identity.sr2&0x80)) return fail("MEC_FLASH_BUSY");
    active=true;
    if (automatic && !detect_images()) return false;
    return state();
}

bool mec_open(const char *model, unsigned dio, unsigned clk, unsigned cs,
              uint32_t offset, uint32_t size, mec_identity *out) {
    error_text=NULL; memset(out,0,sizeof *out);
    if (selected) return fail("MEC_ALREADY_OPEN");
    automatic=request_auto;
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

    if (swd_open(dio,clk,&identity.dpidr) && identify_target() && halt_target()) {
        bool opened = portal ? open_saf_portal() : open_qmspi(cs,offset,size);
        if (opened) {
            *out=identity;
            return true;
        }
    }
    const char *cause=mec_error(); *out=identity;
    /* Once hardware was touched, an incomplete entry must not resume a core
     * with partially restored configuration. Ordinary ID rejection is read-only. */
    if (core_saved) faulted=true;
    (void)mec_close(); error_text=cause; return false;
}

void mec_tick(void) {
    if (active && time_us_64()-touched>30000000) (void)mec_close();
}

static bool saf_state(void) {
    uint32_t v;
    for (unsigned i=0;i<9;i++) {
        if (!swd_read32(SAF_BASE+saf_offsets[i],&v)) return false;
        if (v!=saf_config[i]) return fail("MEC_CONFIG_CHANGED");
    }
    return true;
}
static bool saf_transfer(unsigned op, uint32_t addr, uint8_t *data, unsigned n) {
    uint32_t amount=op==2 ? 4096u : n, v;
    if (op>2 || !amount || (op!=2 && (n>64 || !data)) ||
        addr>identity.capacity || amount>identity.capacity-addr ||
        (addr&4095u)+amount>4096u || (op==2 && (addr&4095u)))
        return fail("MEC_RANGE");
    if (!saf_state() || !swd_read32(SAF_BASE+0x44,&v)) return false;
    if (v&1) return fail("MEC_SAF_BUSY");
    if (op==1) {
        for (unsigned i=0;i<n;i+=4) {
            v=0;
            for (unsigned j=0;j<4 && i+j<n;j++) v|=(uint32_t)data[i+j]<<(8*j);
            if (!swd_write32(SCRATCH+i,v)) return false;
        }
    }
    if (!swd_write32(SAF_BASE+0x28,0x1ff) ||
        !swd_write32(SAF_BASE+0x1c,addr) || !swd_write32(SAF_BASE+0x24,SCRATCH) ||
        !swd_write32(SAF_BASE+0x18,0x0au|(op<<8)|(n<<24)) ||
        !swd_write32(SAF_BASE+0x20,1)) return false;
    uint64_t end=time_us_64()+5000000;
    do {
        if (!swd_read32(SAF_BASE+0x28,&v)) return false;
        if (v&0x1fcu) {
            if (v&0x10) return fail("MEC_SAF_ACCESS_DENIED");
            if (v&4) return fail("MEC_FLASH_TIMEOUT");
            return fail("MEC_SAF_ERROR");
        }
        if (v&1) break;
        if (time_us_64()>=end) return fail("MEC_SAF_TIMEOUT");
        sleep_us(100);
    } while (true);
    if (!swd_read32(SAF_BASE+0x44,&v)) return false;
    if (v&1) return fail("MEC_SAF_BUSY");
    if (op==0) {
        for (unsigned i=0;i<n;i+=4) {
            if (!swd_read32(SCRATCH+i,&v)) return false;
            for (unsigned j=0;j<4 && i+j<n;j++) data[i+j]=(uint8_t)(v>>(j*8));
        }
    }
    touched=time_us_64();
    return true;
}
static bool read_physical(uint32_t addr, uint8_t *data) {
    if (addr>identity.capacity || 256u>identity.capacity-addr) return fail("MEC_RANGE");
    bool old_regions=regions_ready;
    uint32_t old_offset=identity.offset;
    regions_ready=false; identity.offset=0;
    bool okay=read_page(addr,data);
    regions_ready=old_regions; identity.offset=old_offset;
    return okay;
}
static uint8_t tag_crc(const uint8_t *b) {
    unsigned c=0;
    for (unsigned i=0;i<3;i++) {
        c^=b[i];
        for (unsigned j=0;j<8;j++) c=((c<<1)^((c&128)?7:0))&255;
    }
    return (uint8_t)(c^0x55);
}
static bool all_ff(const uint8_t *b,unsigned n) {
    for (unsigned i=0;i<n;i++) if (b[i]!=255) return false;
    return true;
}
static bool detect_images(void) {
    unsigned found=0;
    uint32_t candidates[2]={0,portal?saf_config[1]:identity.capacity};
    uint32_t detected[2]={0,0};
    uint8_t page[256], header[256];
    for (unsigned k=0;k<2;k++) {
        uint32_t start=candidates[k], end=(k==0 && candidates[1]<identity.capacity)?candidates[1]:identity.capacity;
        if (start>=end || end-start<4096u) continue;
        if (!read_physical(start,page)) return false;
        bool valid=true;
        unsigned count=0;
        uint32_t positions[2]={0,0}; mec_image images[2]={{0},{0}};
        for (unsigned i=0;i<2;i++) {
            const uint8_t *tag=page+4*i;
            if (tag_crc(tag)!=tag[3]) continue; /* absent/invalid redundant tag */
            uint32_t p=(mec_le32(tag)&0xffffffu)<<8;
            if (count && p==positions[0]) continue; /* both tags may select one image */
            if (p<256 || p>=end-start || 256u>end-start-p) { valid=false; break; }
            if (!read_physical(start+p,header)) return false;
            if (all_ff(header,256)) continue; /* unused slot, extent unknown */
            if (!mec_image_parse(header,end-start-p,&images[count])) { valid=false; break; }
            positions[count++]=p;
        }
        if (!valid || !count) continue;
        if (count==2 && (positions[0]<positions[1] ? positions[0]+images[0].end>positions[1] :
                        positions[1]+images[1].end>positions[0])) continue;
        if (++found>1) return fail("MEC_LAYOUT_AMBIGUOUS");
        for (unsigned i=0;i<count;i++) detected[i]=start+positions[i];
        identity.count=count; memcpy(identity.image,images,sizeof images);
        tag_base=start; memcpy(tags,page,12);
    }
    if (!found) return fail("MEC_IMAGES_NOT_FOUND");
    memcpy(banks,detected,sizeof banks);
    identity.bank[0]=banks[0]; identity.bank[1]=banks[1];
    identity.offset=banks[0]; identity.size=identity.image[0].span+identity.image[1].span; identity.saf=portal;
    if (portal) {
        unsigned cs=tag_base>=saf_config[1]?1:0;
        uint32_t op=saf_config[4+3*cs];
        identity.writable=(op&255) && (op>>24) && (saf_config[3+3*cs]&255);
    } else identity.writable=!((identity.sr1&0x1d)||(identity.sr2&0xc0)||(identity.sr3&4));
    regions_ready=true;
    return true;
}
/* Preserve every byte outside the declared header/payload. A NOR erase is
 * sector-sized, so boundary sectors are saved, rewritten and fully verified.
 * Erase retains boot headers: no guessed board-specific recovery addresses. */
static uint8_t sector_buffer[MEC_SECTOR_SIZE];
static bool program_physical(uint32_t addr,const uint8_t *data) {
    if (!state() || !arm_write()) return false;
    if (portal) {
        uint8_t chunk[64];
        for (unsigned i=0;i<256;i+=64) {
            memcpy(chunk,data+i,64);
            if (!saf_transfer(1,addr+i,chunk,64)) return false;
        }
        return true;
    }
    if (!flash_address(2,addr,false)) return false;
    for (unsigned i=0;i<256;i+=8)
        if (!transfer(data+i,NULL,8,i+8==256)) return false;
    return ready(1000);
}
static bool rewrite_sector(uint32_t addr,uint32_t first,uint32_t last,const uint8_t *data) {
    uint8_t verify[256];
    if ((addr&4095u) || first<addr || last>addr+4096 || first>=last ||
        addr>identity.capacity-4096) return fail("MEC_RANGE");
    bool changed=false;
    for (unsigned p=0;p<4096;p+=256)
        if (!read_physical(addr+p,sector_buffer+p)) return false;
    for (uint32_t a=first;a<last;a++) {
        uint8_t next=data?data[a-first]:255;
        if (sector_buffer[a-addr]!=next) changed=true;
        sector_buffer[a-addr]=next;
    }
    if (!changed) return true;
    if (!state() || !arm_write()) return false;
    modified=true;
    if (portal) {
        if (!saf_transfer(2,addr,NULL,0)) return false;
    } else if (!flash_address(0x20,addr,true) || !ready(5000)) return false;
    for (unsigned p=0;p<4096;p+=256) {
        if (!read_physical(addr+p,verify)) return false;
        if (!all_ff(verify,256)) return fail("MEC_ERASE_VERIFY");
    }
    for (unsigned p=0;p<4096;p+=256)
        if (!all_ff(sector_buffer+p,256) && !program_physical(addr+p,sector_buffer+p)) return false;
    for (unsigned p=0;p<4096;p+=256) {
        if (!read_physical(addr+p,verify)) return false;
        if (memcmp(verify,sector_buffer+p,256)) return fail("MEC_WRITE_VERIFY");
    }
    return state();
}
static bool auto_erase(uint32_t addr) {
    unsigned i=image_index(&addr); const mec_image *im=&identity.image[i];
    uint32_t first=addr>im->payload?addr:im->payload;
    uint32_t last=addr+4096<im->end?addr+4096:im->end;
    modified=true;
    if (first>=last) return true;
    first+=banks[i]; last+=banks[i];
    while (first<last) {
        uint32_t sector=first&~4095u, end=sector+4096;
        if (end>last) end=last;
        if (!rewrite_sector(sector,first,end,NULL)) return false;
        first=end;
    }
    return true;
}
static bool auto_write(uint32_t addr,const uint8_t *data) {
    unsigned i=image_index(&addr); const mec_image *im=&identity.image[i];
    if (!addr) {
        mec_image incoming;
        if (!mec_image_parse(data,identity.capacity-banks[i],&incoming) ||
            incoming.payload!=im->payload || incoming.length!=im->length || incoming.end!=im->end)
            return fail("MEC_IMAGE_LAYOUT_CHANGED");
    }
    uint8_t current[256], wanted[256];
    bool any=false;
    for (unsigned j=0;j<256;j++) {
        if (mec_image_owns(im,addr+j)) any=true;
        else if (data[j]!=255) return fail("MEC_IMAGE_PADDING");
    }
    if (!any) return true;
    uint32_t physical_addr=banks[i]+addr;
    if (!read_physical(physical_addr,current)) return false;
    bool changed=false, erase=false;
    for (unsigned j=0;j<256;j++) {
        wanted[j]=mec_image_owns(im,addr+j)?data[j]:current[j];
        if (wanted[j]!=current[j]) changed=true;
        if ((current[j]&wanted[j])!=wanted[j]) erase=true;
    }
    if (!changed) return true;
    modified=true;
    if (erase) return rewrite_sector(physical_addr&~4095u,physical_addr,physical_addr+256,wanted);
    if (!program_physical(physical_addr,wanted) || !read_physical(physical_addr,current)) return false;
    return !memcmp(current,wanted,256) || fail("MEC_WRITE_VERIFY");
}
bool mec_open_auto1503(unsigned dio,unsigned clk,mec_identity *out) {
    request_auto=true;
    bool okay=mec_open("MEC1503",dio,clk,0,0,0,out);
    request_auto=false;
    return okay;
}
