/* SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "pico/stdlib.h"
#include "i2c_bus.h"
#include "device_runtime.h"
#include "usb_commands.h"
#include "line_reader.h"
#include "npcx.h"
#include "mec.h"
#include "mec1663.h"
#include <stdio.h>
static command_buffer input;
int main(void) {
    stdio_init_all(); set_pins(3,2);
    while (true) {
        int c=getchar_timeout_us(5000);
        if (c==PICO_ERROR_TIMEOUT) { device_tick(); continue; }
        int ready = command_feed(&input,c);
        if (ready > 0) usb_command(input.text);
        else if (ready < 0) {
            if (mec1663_active()) (void)mec1663_close();
            else if (mec_active()) (void)mec_close();
            else if (npcx_active()) (void)npcx_close();
            else release_bus();
            puts("ERR LINE_TOO_LONG");
        }
    }
}
