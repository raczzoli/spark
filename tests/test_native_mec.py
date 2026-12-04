# SPDX-License-Identifier: GPL-2.0-or-later
"""Production MEC firmware against an independent QMSPI FIFO / NOR model."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from app.mec_models import MEC_ENGINE_PROFILES as MEC_MODELS, JEDEC_SIZES

ROOT = Path(__file__).resolve().parents[1]


class NativeMecTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = [sys.executable, "-m", "ziglang", "cc"] if importlib.util.find_spec("ziglang") else [os.environ.get("CC") or shutil.which("cc") or "gcc"]
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.binaries = {}
        sources = {"mec": ["tests/native/mec_harness.c", "firmware/mec.c", "firmware/mec_commands.c",
                           "firmware/npcx.c", "firmware/npcx_commands.c", "firmware/ec_commands.c", "firmware/device_runtime.c", "firmware/usb_commands.c", "firmware/usb_output.c", "tests/native/mec1663_stub.c"]}
        for name, files in sources.items():
            exe = Path(cls.temp.name) / (name + ".exe")
            result = subprocess.run(compiler + ["-std=c11", "-Wall", "-Wextra", "-Werror", "-Itests/native", "-Ifirmware", *files, "-o", str(exe)], cwd=ROOT, capture_output=True, text=True, timeout=180)
            if result.returncode:
                raise RuntimeError(result.stdout + result.stderr)
            cls.binaries[name] = exe

    def run_c(self, engine, *args):
        return subprocess.check_output([str(self.binaries[engine]), *map(str, args)], text=True, timeout=30).splitlines()

    def target(self, fault="normal", model=None, soc=None, jedec=0x620613, offset=4096, size=8192, cs=0, commands=()):
        model = model or next(m for m in MEC_MODELS if m.name == "MEC1521")
        soc = soc if soc is not None else (model.device << 16 | (model.sub_ids[0] << 8 if model.sub_ids else 0) | 1)
        return self.run_c("mec", model.name, f"{soc:08X}", f"{jedec:06X}", fault,
                          JEDEC_SIZES.get(jedec, 512*1024), offset, size, cs, *commands)

    def test_retained_engine_profiles_and_package_ids_against_simulator(self):
        for model in MEC_MODELS:
            for sub in model.sub_ids or (0,):
                for cs in range(model.cs_count):
                    with self.subTest(model=model.name, sub=sub, cs=cs):
                        result = self.target(model=model, soc=model.device << 16 | sub << 8 | 1, cs=cs)
                        self.assertEqual(result[0], "ROUNDTRIP_OUTSIDE_REGION_UNCHANGED")
                        self.assertEqual(result[-1], "CLOSE=1 RELEASED=1 HALTED=1 WDT=0")

    def test_every_flash_capacity_and_last_sector(self):
        for jedec, capacity in JEDEC_SIZES.items():
            self.assertEqual(self.target(jedec=jedec, offset=capacity-8192)[0], "ROUNDTRIP_OUTSIDE_REGION_UNCHANGED")

    def test_auto1503_direct_spi_three_and_four_byte_addresses(self):
        for jedec, capacity, offset in ((0xEF4017, 8*1024*1024, 4096),
                                        (0xEF4018, 16*1024*1024, 4096),
                                        (0xEF4019, 32*1024*1024, 0x1100000),
                                        (0xEF4020, 64*1024*1024, 0x2100000)):
            result = self.run_c("mec", "MEC1503", "00201401", f"{jedec:06X}", "auto1503", capacity, offset, 524288, 0)
            self.assertEqual(result, ["AUTO_SPI_ROUNDTRIP_OUTSIDE_IMAGES_UNCHANGED", "CLOSE=1 RELEASED=1 HALTED=1 WDT=0"])

    def test_full_single_read_and_read_only_cleanup(self):
        for jedec in (0x620613, 0xEF4012):
            result = self.target("single_read", jedec=jedec, offset=0, size=0)
            self.assertEqual(result, ["READ_ONCE_NO_WRITES", "CLOSE=1 RELEASED=1 HALTED=0 WDT=1"])
        self.assertEqual(self.target("halted")[-1], "CLOSE=1 RELEASED=1 HALTED=1 WDT=1")

    def test_reject_identity_unknown_flash_region_and_cs(self):
        for kwargs in (dict(soc=0x00223401), dict(soc=0x00239901), dict(soc=0x002334FF),
                       dict(jedec=0x123456), dict(offset=1), dict(size=1), dict(offset=0x1000000),
                       dict(offset=512*1024-4096), dict(model=next(m for m in MEC_MODELS if m.name == "MEC1701"), cs=1), dict(fault="cpu")):
            with self.subTest(kwargs=kwargs):
                result = self.target(**kwargs)[0]
                self.assertTrue(result.startswith("OPEN_ERROR"), result)
                self.assertIn("FLASH=0 RELEASED=1", result)

    def test_controller_ownership_and_hardware_entry_errors(self):
        for fault, error in (("saf", "MEC_SAF_ACTIVE"), ("controller_busy", "MEC_QMSPI_BUSY"),
                             ("fifo_busy", "MEC_QMSPI_FIFO_BUSY"), ("watchdog", "MEC_WATCHDOG"),
                             ("halt", "MEC_HALT_TIMEOUT"), ("qtimeout", "MEC_QMSPI_TIMEOUT"),
                             ("qerror", "MEC_QMSPI_ERROR"), ("rxcount", "MEC_QMSPI_RX_COUNT"),
                             ("pending_irq", "MEC_QMSPI_PENDING_IRQ"), ("busy_entry", "MEC_FLASH_BUSY")):
            self.assertTrue(self.target(fault)[0].startswith("OPEN_ERROR " + error))

    def test_protection_failed_wel_busy_and_erase_verification(self):
        for fault, error in (("protected", "MEC_FLASH_PROTECTED"), ("cmp", "MEC_FLASH_PROTECTED"),
                             ("wps", "MEC_FLASH_PROTECTED"), ("wel", "MEC_WRITE_ENABLE"),
                             ("busy", "MEC_FLASH_TIMEOUT"), ("ignore_erase", "MEC_ERASE_VERIFY"),
                             ("corrupt_write", "MEC_WRITE_VERIFY")):
            self.assertEqual(self.target(fault, jedec=0xEF4013)[0], error)

    def test_identity_change_reset_configuration_and_bounds_latch_fault(self):
        for fault, error in (("idchange", "MEC_ID_CHANGED"), ("flashchange", "MEC_FLASH_CHANGED"),
                             ("configchange", "MEC_CONFIG_CHANGED"), ("midreset", "MEC_SESSION_LOST"),
                             ("bounds", "BOUNDS_REJECTED")):
            self.assertEqual(self.target(fault)[0], error)

    def test_cleanup_and_expiry_do_not_boot_partial_image(self):
        self.assertEqual(self.target("io")[-1], "CLOSE=0 RELEASED=1 HALTED=1 WDT=0")
        self.assertEqual(self.target("expiry")[-1], "CLOSE=1 RELEASED=1 HALTED=0 WDT=1")
        self.assertEqual(self.target("expiry_after_erase")[-1], "CLOSE=1 RELEASED=1 HALTED=1 WDT=0")

    def test_usb_parser_tagging_and_cross_tool_isolation(self):
        commands = ("@12345678 MECCHECK", "REGREAD 00", "NPCXOPEN NPCX997KAABX 3 2", "ENEOPEN KB9052",
                    "PDREAD 38 0 16", "SMBOPEN 7 9 1 5", "MECWRITE 000000 XYZ", "MECERASE FFFFFFF",
                    "MECOPEN BAD 3 3 0 0 0", "RELEASE", "REGREAD 00", "PDREAD 38 0 16", "SMBOPEN 7 9 1 5")
        result = self.target("parser", commands=commands)
        self.assertEqual(result[:10], ["@12345678 MECCHECK OK", *["ERR MEC_ACTIVE"]*5,
                                      *["ERR MEC_ARGUMENT"]*3, "OK"])
        self.assertEqual(result[10:13], ["ITE_DISPATCH", "PD_DISPATCH", "SMB_DISPATCH"])
        for close in ("MECCLOSE", "RELEASE", "ENDSESSION"):
            result = self.target("parser", commands=(close, "MECOPEN MEC1521 3 2 0 00001000 00002000", "MECCHECK"))
            self.assertEqual(result[0], "OK")
            self.assertTrue(result[1].startswith("MECOPEN DPIDR="))
            self.assertEqual(result[2], "MECCHECK OK")
