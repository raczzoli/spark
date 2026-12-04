/* SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
/* Lifecycle boundary shared by EC and battery tools. */
#include "device_runtime.h"
#include "i2c_bus.h"
#include "ite_dbgr.h"
#include "ene_edi.h"
#include "smbus.h"
#include "npcx.h"
#include "mec.h"
#include "mec1663.h"

void device_tick(void) {
    if (mec1663_active()) mec1663_tick();
    else if (mec_active()) mec_tick();
    else if (npcx_active()) npcx_tick();
    else if (smb_active()) smb_tick();
    else dbgr_hold_tick();
}
bool device_release(void) {
    /* Finish SWD cleanup before another engine can release shared GPIOs. */
    bool okay = mec1663_close();
    bool npcx_okay = npcx_close();
    okay = okay && npcx_okay;
    bool mec_okay = mec_close();
    okay = okay && mec_okay;
    smb_close();
    /* RELEASE retains the ITE debug hold for legacy host connections. */
    bool ene_okay = ene_close();
    release_bus();
    return okay && ene_okay;
}
bool device_end_session(void) {
    bool okay = mec1663_close();
    bool npcx_okay = npcx_close();
    okay = okay && npcx_okay;
    bool mec_okay = mec_close();
    okay = okay && mec_okay;
    smb_close();
    dbgr_end_session();
    bool ene_okay = ene_close();
    return okay && ene_okay;
}
