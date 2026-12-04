# SPDX-License-Identifier: GPL-2.0-or-later
"""Production SAF firmware with independent portal/NOR/DMA and USB models."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class NativeMec1503Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = [sys.executable, "-m", "ziglang", "cc"] if importlib.util.find_spec("ziglang") else [os.environ.get("CC") or shutil.which("cc") or "gcc"]
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.exe = Path(cls.temp.name) / "mec_saf.exe"
        files = ["tests/native/mec_saf_harness.c", "firmware/mec.c", "firmware/mec_commands.c",
                 "firmware/npcx.c", "firmware/npcx_commands.c", "firmware/ec_commands.c",
                 "firmware/device_runtime.c", "firmware/usb_commands.c", "firmware/usb_output.c", "tests/native/mec1663_stub.c"]
        result = subprocess.run(compiler + ["-std=c11", "-Wall", "-Wextra", "-Werror", "-Itests/native", "-Ifirmware", *files, "-o", str(cls.exe)], cwd=ROOT, capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)
        cls.parser = Path(cls.temp.name) / "mec_image.exe"
        result = subprocess.run(compiler + ["-std=c11", "-Wall", "-Wextra", "-Werror", "-Ifirmware", "tests/native/mec_image_harness.c", "-o", str(cls.parser)], cwd=ROOT, capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)

    def run_c(self, *args):
        return subprocess.check_output([str(self.exe), *args], text=True, timeout=30).splitlines()

    def test_native_parser_against_microchip_generated_reference_images(self):
        evidence = json.loads((ROOT/"tests/fixtures/mec1503_image_evidence.json").read_text())
        for case in evidence["cases"]:
            result = subprocess.check_output([str(self.parser), case["header_hex"], str(128*1024*1024)], text=True).strip()
            expected = (case["payload_offset"], case["payload_length"], case["image_end"], (case["image_end"]+4095)&~4095, int(case["encrypted"]))
            self.assertEqual(tuple(map(int, result.split())), expected)
            result = subprocess.check_output([str(self.parser), case["header_hex"], str(case["image_end"]-1)], text=True).strip()
            self.assertEqual(result, "REJECT")

    def test_complete_read_write_erase_verify_preserves_other_regions(self):
        for case in ("normal", "second", "relocated", "unaligned", "different_sizes", "gap", "large_gap", "header_update", "single", "duplicate", "encrypted", "unknown", "vector", "flashmap", "badtag", "oneblank"):
            with self.subTest(case=case):
                self.assertEqual(self.run_c(case), ["ROUNDTRIP_OUTSIDE_IMAGES_UNCHANGED", "CLOSE=1 RELEASED=1 HALTED=1 WDT=0"])

    def test_full_single_read_restores_sram_and_controller(self):
        self.assertEqual(self.run_c("read"), ["READ_ONCE", "CLOSE=1 RELEASED=1 HALTED=0 WDT=1"])

    def test_erase_then_reconnect_and_restore_distinct_images(self):
        self.assertEqual(self.run_c("recovery"), ["ERASE_REOPEN_RESTORE", "CLOSE=1 RELEASED=1 HALTED=1 WDT=0"])
        self.assertEqual(self.run_c("interrupted"), ["ERASE_REOPEN_RESTORE", "CLOSE=1 RELEASED=1 HALTED=1 WDT=0"])
        for case in ("blank", "unknownblank"):
            self.assertEqual(self.run_c(case)[0], "OPEN_ERROR MEC_IMAGES_NOT_FOUND")

    def test_reject_ambiguous_corrupt_unrecognized_or_outside_layouts(self):
        for case in ("overlap", "outofrange", "badheader", "unknownblank"):
            with self.subTest(case=case):
                self.assertEqual(self.run_c(case), ["OPEN_ERROR MEC_IMAGES_NOT_FOUND"])
        self.assertEqual(self.run_c("ambiguous"), ["OPEN_ERROR MEC_LAYOUT_AMBIGUOUS"])

    def test_entry_checks_before_flash_mutations(self):
        for case, error in (("entrybusy", "MEC_SAF_BUSY"), ("pending", "MEC_SAF_PENDING_IRQ"),
                            ("geometry", "MEC_SAF_GEOMETRY"), ("badid", "MEC_MODEL_ID"),
                            ("denied_entry", "MEC_SAF_ACCESS_DENIED")):
            self.assertEqual(self.run_c(case), ["OPEN_ERROR " + error])

    def test_failure_latching_and_no_resume_on_partial_flash(self):
        for case, error in (("readonly", "MEC_FLASH_PROTECTED"), ("config", "MEC_CONFIG_CHANGED"),
                            ("layout", "MEC_LAYOUT_CHANGED"), ("reset", "MEC_SESSION_LOST"),
                            ("identity", "MEC_ID_CHANGED"), ("bounds", "MEC_RANGE"),
                            ("denied", "MEC_SAF_ACCESS_DENIED"), ("hwtimeout", "MEC_FLASH_TIMEOUT"),
                            ("hwerror", "MEC_SAF_ERROR"), ("eraseverify", "MEC_ERASE_VERIFY"),
                            ("writeverify", "MEC_WRITE_VERIFY")):
            with self.subTest(case=case):
                self.assertEqual(self.run_c(case), [error, "CLOSE=1 RELEASED=1 HALTED=1 WDT=0"])

    def test_incomplete_dma_and_lost_swd_never_restore_active_scratch(self):
        for case, error in (("timeout", "MEC_SAF_TIMEOUT"), ("busy", "MEC_SAF_BUSY"), ("io", "INJECTED_SWD_FAULT")):
            self.assertEqual(self.run_c(case), [error, "CLOSE=0 RELEASED=1 HALTED=1 WDT=0"])
        self.assertEqual(self.run_c("expiry"), ["EXPIRED", "CLOSE=1 RELEASED=1 HALTED=0 WDT=1"])

    def test_auto_open_parser_and_existing_engine_isolation(self):
        result = self.run_c("parser", "MEC3OPEN 3 3", "MEC3OPEN 3 2 extra", "MEC3OPEN 24 2", "REGREAD 00", "MECERASE 080000")
        self.assertEqual(result[0], "OK")
        self.assertTrue(result[1].startswith("@12345678 MEC3OPEN DPIDR=2BA01477 SOC=00201401 CAPACITY=33554432 COUNT=2 BASE0=00001000 SPAN0=233472 PAYLOAD0=192 LENGTH0=229376 FLAGS0=00"))
        self.assertIn("SIZE=466944 BACKEND=SAF WRITABLE=1", result[1])
        self.assertIn("MEC1503_AUTO2", result[2].split())
        self.assertEqual(result[3:7], ["ERR MEC_ARGUMENT"]*3 + ["ERR MEC_ACTIVE"])
        self.assertEqual(result[7], "ERR MEC_RANGE")
