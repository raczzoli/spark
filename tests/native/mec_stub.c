/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "mec.h"
bool mec_active(void) { return false; }
bool mec_auto_active(void) { return false; }
bool mec_close(void) { return true; }
void mec_tick(void) {}
bool mec_command(char *cmd) { (void)cmd; return false; }
