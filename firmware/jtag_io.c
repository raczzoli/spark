/* SPDX-License-Identifier: GPL-2.0-or-later */
/* PIO + DMA clock entire scans at 1 MHz, independently of USB/interrupts.
 * Only the selected pins are assigned to PIO; OUT's 32-bit mask supports
 * nonadjacent TMS/TDI pins without taking ownership of other GPIOs. */
#include "jtag_io.h"
#include "i2c_bus.h"
#include "hardware/pio.h"
#include "hardware/dma.h"
#include "hardware/clocks.h"
#include "hardware/gpio.h"
#include "jtag.pio.h"
static PIO port;
static int sm = -1, dma = -1;
static unsigned offset, pins[4];
static int reset_pin = -1;
static uint32_t words[33];
static bool program_loaded;

void jtag_io_close(void) {
    if (dma >= 0) { dma_channel_abort(dma); dma_channel_unclaim(dma); dma = -1; }
    if (sm >= 0) {
        pio_sm_set_enabled(port, sm, false);
        for (unsigned i=0; i<4; i++) {
            gpio_set_dir(pins[i], GPIO_IN);
            gpio_set_function(pins[i], GPIO_FUNC_SIO);
            gpio_disable_pulls(pins[i]);
        }
        pio_sm_unclaim(port, sm); sm = -1;
    }
    if (reset_pin >= 0) {
        gpio_set_dir(reset_pin, GPIO_IN); gpio_disable_pulls(reset_pin); reset_pin = -1;
    }
    if (program_loaded) { pio_remove_program(port, &mec_jtag_program, offset); program_loaded = false; }
}
bool jtag_io_open(unsigned tms, unsigned tck, unsigned tdi, unsigned tdo, int trst) {
    unsigned requested[] = {tms,tck,tdi,tdo};
    for (unsigned i=0; i<4; i++) {
        if (!valid_pin(requested[i]) || (int)requested[i] == trst) return false;
        for (unsigned j=0; j<i; j++) if (requested[i] == requested[j]) return false;
    }
    if (trst < -1 || (trst >= 0 && !valid_pin((unsigned)trst))) return false;
    jtag_io_close();
    port = pio1;
    if (!pio_can_add_program(port, &mec_jtag_program)) return false;
    sm = pio_claim_unused_sm(port, false);
    if (sm < 0) return false;
    for (unsigned i=0; i<4; i++) pins[i] = requested[i];
    offset = pio_add_program(port, &mec_jtag_program); program_loaded = true;
    dma = dma_claim_unused_channel(false);
    if (dma < 0) { jtag_io_close(); return false; }
    pio_sm_config cfg = mec_jtag_program_get_default_config(offset);
    sm_config_set_out_pins(&cfg, 0, 32);
    sm_config_set_in_pins(&cfg, tdo);
    sm_config_set_sideset_pins(&cfg, tck);
    sm_config_set_out_shift(&cfg, true, false, 32);
    sm_config_set_in_shift(&cfg, true, false, 32);
    /* Six PIO cycles per bit: PULL, OUT[1], IN[1], JMP. */
    sm_config_set_clkdiv(&cfg, (float)clock_get_hz(clk_sys) / 6000000.0f);
    pio_sm_init(port, sm, offset, &cfg);
    uint32_t mask = (1u<<tms)|(1u<<tck)|(1u<<tdi);
    for (unsigned i=0; i<4; i++) { gpio_init(pins[i]); gpio_disable_pulls(pins[i]); pio_gpio_init(port,pins[i]); }
    pio_sm_set_pins_with_mask(port, sm, 1u<<tms, mask);
    pio_sm_set_pindirs_with_mask(port, sm, mask, mask|(1u<<tdo));
    reset_pin = trst;
    if (trst >= 0) {
        gpio_init(trst); gpio_disable_pulls(trst); gpio_put(trst,1); gpio_set_dir(trst,GPIO_OUT);
    }
    pio_sm_set_enabled(port,sm,true);
    return true;
}
bool jtag_io_clock(unsigned count, uint32_t tms, uint32_t tdi, uint32_t *tdo) {
    if (sm < 0 || !count || count > 32) return false;
    words[0] = count-1;
    for (unsigned i=0; i<count; i++)
        words[i+1] = (((tms>>i)&1u)<<pins[0]) | (((tdi>>i)&1u)<<pins[2]);
    dma_channel_config cfg = dma_channel_get_default_config(dma);
    channel_config_set_transfer_data_size(&cfg,DMA_SIZE_32);
    channel_config_set_read_increment(&cfg,true);
    channel_config_set_write_increment(&cfg,false);
    channel_config_set_dreq(&cfg,pio_get_dreq(port,sm,true));
    dma_channel_configure(dma,&cfg,&port->txf[sm],words,count+1,true);
    uint64_t deadline = time_us_64()+10000;
    while (pio_sm_is_rx_fifo_empty(port,sm)) {
        if (time_us_64() >= deadline) { jtag_io_close(); return false; }
    }
    uint32_t result = pio_sm_get(port,sm) >> (32-count);
    if (tdo) *tdo = result;
    return true;
}
