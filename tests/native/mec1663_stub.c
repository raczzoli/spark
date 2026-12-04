/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "mec1663.h"
#include "arc.h"
bool mec1663_active(void) { return false; }
bool mec1663_close(void) { return true; }
void mec1663_tick(void) {}
bool mec1663_command(char *cmd) { (void)cmd; return false; }
void arc_set_deadline(unsigned ms) { (void)ms; }
