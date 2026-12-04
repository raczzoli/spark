/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Isolation boundary for pre-existing ITE/SMBus regression harnesses. */
#include "npcx.h"
bool npcx_active(void) { return false; }
bool npcx_close(void) { return true; }
void npcx_tick(void) {}
bool npcx_command(char *cmd) { (void)cmd; return false; }
void swd_set_deadline(unsigned ms) { (void)ms; }
