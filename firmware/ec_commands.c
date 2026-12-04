/* SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
/* EC command routing and legacy ITE/ENE coexistence rules. */
#include <string.h>
#include "ec_commands.h"
#include "device_runtime.h"
#include "ene_edi.h"
#include "usb_output.h"
#include "pd_commands.h"
#include "npcx.h"
#include "mec.h"
#include "mec1663.h"

const char *ec_capabilities(void) {
    return "CAPS AAI64 AAI256 AAIV2_64 AAIV2_256 PAGE64 ENE_EDI ENE_EDI_V2 TAGGED REGIO SPISTATUS FLASHID ERASESECTOR SESSION ITE5 INFO I2CTIMING SMBUS1 PD4CC1 NPCX_SWD1 MEC_SWD1 MEC1503_AUTO2 MEC1663_JTAG1";
}
unsigned ec_command_budget(const char *cmd) {
    if (mec_auto_active() && (!strncmp(cmd,"MECERASE ",9) || !strncmp(cmd,"MECWRITE ",9))) return 90000;
    unsigned budget = 3000;
    if (!strncmp(cmd,"MEC",3)) return 30000;
    if (!strncmp(cmd,"NPCX",4)) return 15000;
    if (!strcmp(cmd,"WAVEPOWER")) budget = 45000;
    else if (!strcmp(cmd,"ENTERDBGR") || !strcmp(cmd,"WAVESWEEP")) budget = 5000;
    else if (!strncmp(cmd,"AAI",3) || !strncmp(cmd,"PAGE64 ",7) ||
             !strncmp(cmd,"ERASESECTOR ",12)) budget = 20000;
    return budget;
}
bool ec_command(char *cmd) {
    if (!strcmp(cmd,"ENDSESSION")) {
        bool npcx = npcx_active(), mec = mec_active() || mec1663_active();
        usb_puts(device_end_session() ? "OK" : mec ? "ERR MEC_CLOSE" : npcx ? "ERR NPCX_CLOSE" : "ERR ENE_CLOSE");
        return true;
    }
    if (!strcmp(cmd,"RELEASE") || !strcmp(cmd,"ENECLOSE")) {
        bool npcx = npcx_active(), mec = mec_active() || mec1663_active();
        usb_puts(device_release() ? "OK" : mec ? "ERR MEC_CLOSE" : npcx ? "ERR NPCX_CLOSE" : "ERR ENE_CLOSE");
        return true;
    }
    if (mec1663_command(cmd)) return true;
    if (mec1663_active()) { usb_puts("ERR MEC16_ACTIVE"); return true; }
    if (mec_command(cmd)) return true;
    if (mec_active()) { usb_puts("ERR MEC_ACTIVE"); return true; }
    if (npcx_command(cmd)) return true;
    if (npcx_active()) { usb_puts("ERR NPCX_ACTIVE"); return true; }
    if (ene_command(cmd)) return true;
    if (ene_is_open()) { usb_puts("ERR ENE_ACTIVE"); return true; }
    if (pd_command(cmd)) return true;
    return ite_command(cmd);
}
