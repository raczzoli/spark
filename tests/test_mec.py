# SPDX-License-Identifier: GPL-2.0-or-later
import tempfile
import json
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from app.ec import FlashError
from app.models import FAMILIES_BY_MANUFACTURER
from app.mec import MecEC
from app.mec_models import MEC_MODELS, MEC_ENGINE_PROFILES, MecSelection
from app.operations import Worker
from app.npcx_models import validate_swd_pins
from app.transport import TransportError

INTEGRATED_MODELS = tuple(m for m in MEC_MODELS if m.name != "MEC1503")


class MecBus:
    def __init__(self, model=INTEGRATED_MODELS[0], size=None):
        self.model = model
        self.size = size or 512*1024
        self.capacity = 512*1024
        self.offset = 0
        self.cs = 0
        self.jedec = 0x620613
        self.soc = model.device << 16 | (model.sub_ids[0] << 8 if model.sub_ids else 0) | 1
        self.memory = bytearray(b"\xff" * self.size)
        self.commands = []
        self.sr1 = self.sr2 = self.sr3 = 0
        self.caps = "CAPS MEC_SWD1"
        self.reply_override = None
        self.fault = ""
        self.closed = False

    def command(self, cmd):
        self.commands.append(cmd)
        words = cmd.split()
        if cmd == "CAPS":
            return self.caps
        if words[0] == "MECOPEN":
            if self.reply_override is not None:
                return self.reply_override
            return f"MECOPEN DPIDR=2BA01477 SOC={self.soc:08X} JEDEC={self.jedec:06X} CAPACITY={self.capacity} OFFSET={self.offset} SIZE={self.size} CS={self.cs} SR1={self.sr1:02X} SR2={self.sr2:02X} SR3={self.sr3:02X}"
        if cmd == "MECCHECK":
            return "MECCHECK OK"
        addr = int(words[1], 16)
        if words[0] == "MECERASE":
            if self.fault == "erase":
                raise TransportError("ERR MEC_FLASH_TIMEOUT")
            assert addr % 4096 == 0 and addr <= self.size-4096
            self.memory[addr:addr+4096] = b"\xff" * 4096
            return cmd + " OK"
        if words[0] == "MECWRITE":
            if self.fault == "write":
                raise TransportError("USB timeout")
            page = bytes.fromhex(words[2])
            assert len(page) == 256 and addr % 256 == 0 and addr <= self.size-256
            self.memory[addr:addr+256] = page
            return f"MECWRITE {addr:06X} OK"
        if words[0] == "MECREAD":
            page = bytes(self.memory[addr:addr+256])
            if self.fault == "verify" and addr == self.size-256:
                page = page[:-1] + bytes([page[-1] ^ 1])
            if self.fault == "address":
                addr += 256
            if self.fault == "short":
                page = page[:-1]
            return f"MECREAD {addr:06X} {page.hex().upper()}"
        raise AssertionError(cmd)

    def close(self):
        self.closed = True


class MecHostTests(unittest.TestCase):
    def test_documented_package_ids_and_register_maps(self):
        evidence = json.loads((Path(__file__).parent / "fixtures/mec_profile_evidence.json").read_text())
        for package in evidence["packages"]:
            model = next(m for m in MEC_ENGINE_PROFILES if m.name == package["model"])
            soc = int(package["soc_masked"], 16) | 1
            self.assertTrue(model.accepts(soc, 0x620613, 524288), package["package"])
            self.assertEqual(package["registers"], {
                "qmspi": 0x40005400 if model.legacy else 0x40070000,
                "wdt_control": 0x40000004 if model.legacy else 0x40000404,
                "sleep4": 0x40080140,
            })
        for package in evidence["excluded_packages"]:
            model = next(m for m in MEC_ENGINE_PROFILES if m.name == "MEC1757B")
            self.assertFalse(model.accepts(int(package["soc_masked"], 16) | 1, 0x620613, 524288))

    def test_catalog_sorted_and_every_profile_has_all_operations(self):
        families = FAMILIES_BY_MANUFACTURER["Microchip"]
        self.assertEqual([p.name for p in families], sorted(p.name for p in families))
        self.assertEqual([p.name for p in families], ["MEC1503", "MEC1527", "MEC1663", "MEC1727"])
        self.assertIsNone(families[0].fixed_flash_size)
        self.assertTrue(families[0].detected_flash_size)
        self.assertTrue(all(p.fixed_flash_size == (262144 if p.name == "MEC1663" else 524288) for p in families[1:]))
        self.assertEqual(families[0].mec_selection, MecSelection("auto"))
        self.assertTrue(all(p.mec_selection == MecSelection("dedicated") for p in families[1:] if p.transport == "mec_swd"))
        for model in INTEGRATED_MODELS:
            bus, ec = self.connect(MecBus(model))
            image = bytes(range(256)) * (bus.size // 256)
            ec.prepare_destructive()
            ec.erase_flash(bus.size, ec.protocol)
            ec.write_flash(image, ec.protocol)
            ec.verify_flash(image)
            self.assertEqual(ec.read_flash(bus.size), image)

    def connect(self, bus=None):
        bus = bus or MecBus()
        ec = MecEC(bus, bus.model.name)
        ec.enter_and_identify()
        return bus, ec

    def test_profiles_match_explicit_model_identity(self):
        for model in INTEGRATED_MODELS:
            bus, ec = self.connect(MecBus(model))
            self.assertEqual(ec.protocol.size, 524288)
            self.assertEqual(ec.identity, (bus.soc, bus.jedec))

    def test_capability_gate_before_any_target_command(self):
        bus = MecBus()
        bus.caps = "CAPS ENE_EDI_V2 ITE5"
        with self.assertRaises(TransportError):
            self.connect(bus)
        self.assertEqual(bus.commands, ["CAPS"])

    def test_invalid_identity_flash_capacity_or_region_rejected(self):
        for field, value in (("soc", 0x00223401), ("soc", 0x00239901), ("jedec", 0x123456),
                             ("capacity", 1024*1024), ("size", 4096), ("offset", 4096), ("sr2", 2),
                             ("jedec", 0xEF4013), ("cs", 1)):
            bus = MecBus()
            setattr(bus, field, value)
            with self.assertRaises(FlashError):
                self.connect(bus)

    def test_malformed_identity_response_rejected(self):
        bus = MecBus()
        bus.reply_override = "MECOPEN SOC=200926 JEDEC=EF4012"
        with self.assertRaises(TransportError):
            self.connect(bus)

    def test_write_full_region_verification_and_progress(self):
        bus, ec = self.connect()
        image = bytes(range(256)) * (bus.size//256)
        ec.erase_flash(bus.size, ec.protocol)
        ec.write_flash(image, ec.protocol)
        progress = []
        ec.verify_flash(image, lambda done, total: progress.append((done, total)))
        self.assertEqual(bus.memory, image)
        self.assertEqual(progress[-1], (bus.size, bus.size))
        self.assertEqual(sum(cmd.startswith("MECREAD ") for cmd in bus.commands), bus.size//256)

    def test_manual_regions_and_external_cs_stop_before_usb(self):
        for selection in (MecSelection("region", 0, 0, 524288), MecSelection("region", 0, 4096, 8192),
                          MecSelection("dedicated", 1), MecSelection("dedicated", 0, 4096, 0)):
            bus = MecBus()
            with self.assertRaises(ValueError):
                MecEC(bus, bus.model.name, selection=selection).enter_and_identify()
            self.assertFalse(bus.commands)

    def test_removed_models_cannot_be_opened_by_application_backend(self):
        for model in MEC_ENGINE_PROFILES:
            if model in MEC_MODELS:
                continue
            bus = MecBus(model)
            with self.assertRaisesRegex(ValueError, "no automatic EC flash profile"):
                MecEC(bus, model.name)
            self.assertFalse(bus.commands)

    def test_dedicated_capacity_and_cs_are_checked_against_request(self):
        bus = MecBus()
        bus.offset, bus.size = 0, bus.capacity
        ec = MecEC(bus, bus.model.name, selection=MecSelection("dedicated"))
        ec.enter_and_identify()
        self.assertEqual(ec.protocol.size, bus.capacity)
        bus.cs = 1
        with self.assertRaises(FlashError):
            ec.enter_and_identify()

    def test_single_read_has_no_extra_passes_or_flash_mutations(self):
        bus, ec = self.connect()
        data = ec.read_flash(bus.size)
        self.assertEqual(data, bytes(bus.memory))
        self.assertEqual(bus.commands[2:], [f"MECREAD {a:06X}" for a in range(0, bus.size, 256)])

    def test_wrong_range_protocol_and_protection_stop_before_erase(self):
        bus, ec = self.connect()
        for operation in (lambda: ec.read_flash(128*1024),
                          lambda: ec.erase_flash(bus.size, replace(ec.protocol, identity=(0, 0))),
                          lambda: ec.write_flash(b"x", ec.protocol)):
            with self.assertRaises(FlashError):
                operation()
        self.assertEqual(len(bus.commands), 2)
        bus.sr1 = 0x1C
        _, ec = self.connect(bus)
        with self.assertRaises(FlashError):
            ec.erase_flash(bus.size, ec.protocol)
        self.assertFalse(any(cmd.startswith("MECERASE") for cmd in bus.commands))

    def test_bad_pages_stop_without_replay(self):
        for fault in ("short", "address"):
            bus, ec = self.connect()
            bus.fault = fault
            with self.assertRaises(TransportError):
                ec.read_flash(bus.size)
            self.assertEqual(sum(c.startswith("MECREAD") for c in bus.commands), 1)

    def test_final_byte_verification_failure_reports_exact_address(self):
        bus, ec = self.connect()
        bus.fault = "verify"
        with self.assertRaisesRegex(FlashError, "0x07FFFF"):
            ec.verify_flash(bytes(bus.memory))

    def test_swd_pins_do_not_require_adjacent_gpio(self):
        validate_swd_pins(3, 10)
        for pins in ((3, 3), (3, 24), (-1, 2), (29, 2)):
            with self.assertRaises(ValueError):
                validate_swd_pins(*pins)

    def run_worker(self, action, bus, fault="", identity=None, size=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mec.bin"
            path.write_bytes(bytes(range(256)) * (bus.size//256))
            profile = next(profile for profile in FAMILIES_BY_MANUFACTURER["Microchip"]
                           if profile.name == bus.model.name)
            worker = Worker(action, "SIMULATED", (3, 2), profile,
                            identity or (bus.soc, bus.jedec), str(path), size or bus.size)
            finished, failed, phases = [], [], []
            worker.finished.connect(lambda *args: finished.append(args))
            worker.failed.connect(failed.append)
            worker.phase.connect(phases.append)
            bus.fault = fault
            with patch("app.operations.ECTransport", return_value=bus):
                worker.run()
            self.assertTrue(bus.closed)
            return finished, failed, phases

    def test_worker_connect_never_sends_ite_commands(self):
        bus = MecBus()
        finished, failed, _ = self.run_worker("connect", bus)
        self.assertEqual(failed, [])
        self.assertFalse(finished[0][1][1])  # no ITE keepalive
        self.assertEqual(bus.commands, ["CAPS", "MECOPEN MEC1527 3 2 0 00000000 00000000"])

    def test_worker_write_orders_erase_program_verify_and_closes(self):
        bus = MecBus()
        finished, failed, phases = self.run_worker("write", bus)
        self.assertEqual(failed, [])
        self.assertEqual(len(finished), 1)
        self.assertEqual(phases, ["Erase", "Programming", "Verification"])
        self.assertIn("MECCHECK", bus.commands)
        first_read = next(i for i, c in enumerate(bus.commands) if c.startswith("MECREAD"))
        last_write = max(i for i, c in enumerate(bus.commands) if c.startswith("MECWRITE"))
        self.assertGreater(first_read, last_write)

    def test_worker_identity_change_blocks_destructive_command(self):
        bus = MecBus()
        finished, failed, _ = self.run_worker("erase", bus, identity=(0x200927, bus.jedec))
        self.assertFalse(finished)
        self.assertEqual(len(failed), 1)
        self.assertFalse(any(c.startswith("MECERASE") for c in bus.commands))

    def test_worker_stops_at_first_erase_write_or_verification_failure(self):
        for fault in ("erase", "write", "verify"):
            bus = MecBus()
            finished, failed, phases = self.run_worker("write", bus, fault)
            self.assertFalse(finished)
            self.assertEqual(len(failed), 1)
            if fault == "erase":
                self.assertEqual(phases, ["Erase"])
                self.assertEqual(sum(c.startswith("MECERASE") for c in bus.commands), 1)
            if fault == "write":
                self.assertNotIn("Verification", phases)
                self.assertEqual(sum(c.startswith("MECWRITE") for c in bus.commands), 1)
