# SPDX-License-Identifier: GPL-2.0-or-later
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class NativeMec1663Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = [sys.executable, "-m", "ziglang", "cc"] if importlib.util.find_spec("ziglang") else [os.environ.get("CC") or shutil.which("cc") or "gcc"]
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.binaries = {}
        for name, sources in {
            "arc": ["tests/native/arc_harness.c", "firmware/arc.c"],
            "mec": ["tests/native/mec1663_harness.c", "firmware/mec1663.c", "firmware/mec1663_commands.c",
                    "firmware/device_runtime.c", "firmware/ec_commands.c", "firmware/usb_commands.c",
                    "firmware/usb_output.c", "tests/native/npcx_stub.c", "tests/native/mec_stub.c"],
        }.items():
            exe = Path(cls.temp.name) / (name + ".exe")
            result = subprocess.run(compiler + ["-std=c11", "-Wall", "-Wextra", "-Werror", "-Itests/native", "-Ifirmware", *sources, "-o", str(exe)], cwd=ROOT, capture_output=True, text=True, timeout=180)
            if result.returncode:
                raise RuntimeError(result.stdout + result.stderr)
            cls.binaries[name] = exe

    def run_c(self, engine, *args):
        return subprocess.check_output([str(self.binaries[engine]), *args], text=True, timeout=30).splitlines()

    def test_arc_tap_exact_transactions_and_core_control(self):
        self.assertEqual(self.run_c("arc"), ["TAP_ROUNDTRIP_EXACT_TRANSACTIONS_HALT_RESUME"])

    def test_arc_faults_and_timeouts(self):
        for case, error in (("bus", "ARC_BUS_FAULT"), ("timeout", "ARC_READY_TIMEOUT"),
                            ("halt", "ARC_HALT_TIMEOUT"), ("budget", "ARC_COMMAND_TIMEOUT"),
                            ("id", "ARC_DEBUG_TAP RELEASED=1"), ("io", "ARC_JTAG_IO RELEASED=1")):
            with self.subTest(case=case):
                self.assertEqual(self.run_c("arc", case), [error])

    def test_full_roundtrip_and_reconnect_after_erase(self):
        for case in ("normal", "reopen"):
            self.assertEqual(self.run_c("mec", case), ["FULL_256K_ROUNDTRIP_EEPROM_AND_TAIL_PRESERVED", "CLOSE=1 RELEASED=1 HALTED=1 WDT=0"])

    def test_read_cleanup_preserves_core_and_watchdog_state(self):
        for case, halted in (("read", 0), ("halted", 1), ("glitch", 0)):
            self.assertEqual(self.run_c("mec", case), ["READ_COMPLETE_NO_FLASH_WRITES", f"CLOSE=1 RELEASED=1 HALTED={halted} WDT=1"])
        self.assertEqual(self.run_c("mec", "expiry"), ["CLOSE=1 RELEASED=1 HALTED=0 WDT=1"])

    def test_entry_checks_before_flash_mutations(self):
        for case, error in (("id", "MEC16_ID"), ("halt", "INJECTED_ARC_IO"), ("wdt", "MEC16_WATCHDOG"),
                            ("busy_entry", "MEC16_FLASH_BUSY"), ("boot", "MEC16_FLASH_READ_PROTECTED"),
                            ("data", "MEC16_FLASH_READ_PROTECTED")):
            self.assertEqual(self.run_c("mec", case), [f"OPEN_ERROR {error} RELEASED=1 MUTATIONS=0"])

    def test_faults_latch_and_do_not_resume_partial_firmware(self):
        for case, error in (("bootlock", "MEC16_FLASH_PROTECTED"), ("stuck", "MEC16_FLASH_ERROR"),
                            ("fifo", "MEC16_FLASH_TIMEOUT"), ("io", "INJECTED_ARC_IO"),
                            ("ignoreerase", "MEC16_ERASE_VERIFY"), ("corrupt", "MEC16_WRITE_VERIFY"),
                            ("unstable", "MEC16_UNSTABLE_READ"), ("reset", "MEC16_CORE_RUNNING"),
                            ("identity", "MEC16_ID_CHANGED"), ("configuration", "MEC16_CONFIG_CHANGED"),
                            ("needs_erase", "MEC16_NEEDS_ERASE"), ("bounds", "BOUNDS_REJECTED")):
            with self.subTest(case=case):
                lines = self.run_c("mec", case)
                self.assertEqual(lines[0], error)
                self.assertIn("RELEASED=1", lines[-1])
        self.assertEqual(self.run_c("mec", "cleanup")[-1], "CLOSE=0 RELEASED=1 HALTED=1 WDT=0")

    def test_usb_tagging_parsing_and_engine_isolation(self):
        commands = ("@12345678 MEC16CHECK", "REGREAD 00", "MECOPEN MEC1527 3 2 0 0 0", "NPCXOPEN NPCX997KAABX 3 2",
                    "ENEOPEN KB9052", "SMBOPEN 7 9 1 5", "PDREAD 38 0 16", "MEC16WRITE 000000 XYZ",
                    "MEC16ERASE 000000 trailing", "MEC16OPEN 3 2 3 5 -1", "RELEASE", "REGREAD 00")
        self.assertEqual(self.run_c("mec", "parser", *commands), ["@12345678 MEC16CHECK OK", *["ERR MEC16_ACTIVE"]*6,
                        *["ERR MEC16_ARGUMENT"]*3, "OK", "ITE_DISPATCH"])
        for close in ("MEC16CLOSE", "RELEASE", "ENDSESSION"):
            lines = self.run_c("mec", "parser", close, "MEC16OPEN 3 2 4 5 -1", "MEC16CHECK")
            self.assertEqual(lines[0], "OK")
            self.assertTrue(lines[1].startswith("MEC16OPEN TAP=200024B1 SOC=0142 SIZE=262144"))
            self.assertEqual(lines[2], "MEC16CHECK OK")
