# SPDX-License-Identifier: GPL-2.0-or-later
"""Production SWD on GPIO edges and NPCX on an independent FIU/NOR model."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from app.npcx_models import NPCX_MODELS, JEDEC_SIZES

ROOT = Path(__file__).resolve().parents[1]


class NativeNpcxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = [sys.executable, "-m", "ziglang", "cc"] if importlib.util.find_spec("ziglang") else [os.environ.get("CC") or shutil.which("cc") or "gcc"]
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.binaries = {}
        sources = {
            "swd": ["tests/native/swd_harness.c", "firmware/swd.c"],
            "npcx": ["tests/native/npcx_harness.c", "firmware/npcx.c", "firmware/npcx_commands.c",
                     "firmware/mec.c", "firmware/mec_commands.c", "firmware/ec_commands.c", "firmware/device_runtime.c", "firmware/usb_commands.c", "firmware/usb_output.c", "tests/native/mec1663_stub.c"],
        }
        for name, files in sources.items():
            exe = Path(cls.temp.name) / (name + ".exe")
            result = subprocess.run(compiler + ["-std=c11", "-Wall", "-Wextra", "-Werror", "-Itests/native", "-Ifirmware", *files, "-o", str(exe)], cwd=ROOT, capture_output=True, text=True, timeout=180)
            if result.returncode:
                raise RuntimeError(result.stdout + result.stderr)
            cls.binaries[name] = exe

    def run_c(self, engine, *args):
        return subprocess.check_output([str(self.binaries[engine]), *map(str, args)], text=True, timeout=30).splitlines()

    def target(self, fault="normal", model=None, soc=None, jedec=None, size=None, commands=()):
        model = model or NPCX_MODELS[0]
        size = size or model.sizes[0]
        jedec = jedec or next(key for key, value in JEDEC_SIZES.items() if value == size)
        soc = soc if soc is not None else (0x200000 | model.generation << 8 | (model.device or 0x26))
        return self.run_c("npcx", model.command, f"{soc:06X}", f"{jedec:06X}", fault, size, *commands)

    def test_swd_wire_roundtrip_posted_reads_lanes_and_1k_boundaries(self):
        for scenario in ("normal", "wait"):
            result = self.run_c("swd", scenario)
            self.assertIn("WORDS=1024 BYTES=4096", result[0])
            self.assertEqual(result[-1], "PINS_RELEASED")

    def test_swd_faults_never_publish_data_or_retry_accepted_operations(self):
        for scenario, error in (("parity", "SWD_PARITY"), ("timeout", "SWD_WAIT_TIMEOUT"), ("fault", "SWD_FAULT"), ("noack", "SWD_NO_ACK"), ("deadline", "SWD_COMMAND_TIMEOUT"), ("sticky", "SWD_AP_ERROR")):
            with self.subTest(scenario=scenario):
                result = self.run_c("swd", scenario)
                self.assertIn("ERROR " + error, result[0])
                self.assertEqual(result[-1], "PINS_RELEASED")

    def test_swd_rejects_wrong_dap_ap_and_power_timeout(self):
        for scenario, error in (("dpid", "SWD_DPIDR"), ("ap", "SWD_AHB_AP"), ("power", "SWD_POWER_TIMEOUT")):
            self.assertEqual(self.run_c("swd", scenario), [f"OPEN_ERROR {error} RELEASED=1"])

    def test_all_profiles_all_documented_capacities_roundtrip(self):
        for model in NPCX_MODELS:
            for size in model.sizes:
                with self.subTest(model=model.name, size=size):
                    result = self.target(model=model, size=size)
                    self.assertTrue(result[0].startswith("ROUNDTRIP"))
                    self.assertEqual(result[-1], "CLOSE=1 RELEASED=1 SR_WRITES=0 HALTED=1")

    def test_full_single_reads_each_capacity(self):
        for size in JEDEC_SIZES.values():
            result = self.target("single_read", size=size)
            self.assertIn("READ_ONCE_ASCENDING_NO_FLASH_WRITES", result)
            self.assertEqual(result[-1], "CLOSE=1 RELEASED=1 SR_WRITES=0 HALTED=0")

    def test_vendor_generation_device_capacity_and_cpu_gates(self):
        for kwargs in (dict(soc=0x100926), dict(soc=0x200726), dict(model=NPCX_MODELS[4], soc=0x200921),
                       dict(soc=0x200900), dict(soc=0x2009FF), dict(jedec=0xEF4015),
                       dict(model=NPCX_MODELS[1], size=512*1024), dict(fault="cpu")):
            result = self.target(**kwargs)[0]
            self.assertTrue(result.startswith("OPEN_ERROR"), result)
            self.assertIn("FLASH=0 RELEASED=1", result)

    def test_protection_busy_and_failed_wel_stop_without_status_changes(self):
        for scenario, error in (("protected", "NPCX_FLASH_PROTECTED"), ("cmp", "NPCX_FLASH_PROTECTED"),
                                ("busy", "NPCX_FLASH_TIMEOUT"), ("wel", "NPCX_WRITE_ENABLE")):
            result = self.target(scenario)
            self.assertEqual(result[0], error)
            self.assertEqual(result[-1], "CLOSE=1 RELEASED=1 SR_WRITES=0 HALTED=1")

    def test_uma_lock_timeout_active_cs_and_halt_failure(self):
        for scenario, error in (("lock", "NPCX_FIU_LOCKED"), ("uma", "NPCX_UMA_TIMEOUT"),
                                ("selected", "NPCX_FIU_BUSY"), ("halt", "NPCX_HALT_TIMEOUT"), ("config", "NPCX_CONFIG")):
            self.assertTrue(self.target(scenario)[0].startswith("OPEN_ERROR " + error))

    def test_identity_change_reset_and_bounds_latch_session_failure(self):
        for scenario, error in (("idchange", "NPCX_ID_CHANGED"), ("flashchange", "NPCX_FLASH_CHANGED"),
                                ("midreset", "NPCX_SESSION_LOST"), ("bounds", "BOUNDS_REJECTED")):
            self.assertEqual(self.target(scenario)[0], error)

    def test_cleanup_releases_pins_even_when_target_no_longer_responds(self):
        self.assertEqual(self.target("io")[-1], "CLOSE=0 RELEASED=1 SR_WRITES=0 HALTED=1")
        self.assertIn("EXPIRED_RELEASED", self.target("expiry"))
        result = self.target("expiry_after_erase")
        self.assertIn("EXPIRED_RELEASED", result)
        self.assertEqual(result[-1], "CLOSE=1 RELEASED=1 SR_WRITES=0 HALTED=1")

    def test_qe_bit_and_original_halt_state_preserved(self):
        self.assertEqual(self.target("qe")[-1], "CLOSE=1 RELEASED=1 SR_WRITES=0 HALTED=1")
        self.assertEqual(self.target("halted")[-1], "CLOSE=1 RELEASED=1 SR_WRITES=0 HALTED=1")

    def test_parser_and_tagged_reply_and_cross_tool_isolation(self):
        commands = ("@12345678 NPCXCHECK", "REGREAD 00", "ENEOPEN KB9052", "PDREAD 38 0 16", "SMBOPEN 7 9 1 5",
                    "NPCXWRITE 000000 XYZ", "NPCXERASE FFFFFFF", "NPCXOPEN BAD 3 3", "RELEASE", "REGREAD 00", "PDREAD 38 0 16", "SMBOPEN 7 9 1 5")
        result = self.target("parser", commands=commands)
        self.assertEqual(result[:9], ["@12345678 NPCXCHECK OK", *["ERR NPCX_ACTIVE"]*4, *["ERR NPCX_ARGUMENT"]*3, "OK"])
        self.assertEqual(result[9:12], ["ITE_DISPATCH", "PD_DISPATCH", "SMB_DISPATCH"])
        # ITE session cleanup releases the same GPIOs; it must follow SWD close.
        for close_command in ("ENDSESSION", "RELEASE", "NPCXCLOSE"):
            with self.subTest(close_command=close_command):
                result = self.target("parser", commands=(close_command, "NPCXOPEN NPCX997KAABX 3 2", "NPCXOPEN NPCX997KAABX 3 2", "NPCXCHECK"))
                self.assertEqual(result[0], "OK")
                self.assertTrue(result[1].startswith("NPCXOPEN DPIDR="))
                self.assertTrue(result[2].startswith("NPCXOPEN DPIDR="))
                self.assertEqual(result[3], "NPCXCHECK OK")
