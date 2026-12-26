/* SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
/* Lifecycle boundary shared by EC and PD tools. */
#include "device_runtime.h"
#include "i2c_bus.h"
#include "ite_dbgr.h"
#include "ene_edi.h"
#include "npcx.h"
#include "mec.h"
#include "mec1663.h"

void device_tick(void) {
    if (mec1663_active()) mec1663_tick();
    else if (mec_active()) mec_tick();
    else if (npcx_active()) npcx_tick();
    else dbgr_hold_tick();
}

static bool close_debug_engines(void) {
    /* Finish all JTAG/SWD cleanup before releasing shared GPIOs, even on error. */
    bool jtag_ok = mec1663_close();
    bool npcx_ok = npcx_close();
    bool mec_ok = mec_close();
    return jtag_ok && npcx_ok && mec_ok;
}

bool device_release(void) {
    bool okay = close_debug_engines();
    /* RELEASE retains the ITE debug hold for legacy host connections. */
    bool ene_okay = ene_close();
    release_bus();
    return okay && ene_okay;
}

bool device_end_session(void) {
    bool okay = close_debug_engines();
    dbgr_end_session();
    bool ene_okay = ene_close();
    return okay && ene_okay;
}
