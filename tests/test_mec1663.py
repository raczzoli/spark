# SPDX-License-Identifier: GPL-2.0-or-later
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from app.ec import FlashError
from app.models import FAMILIES_BY_MANUFACTURER
from app.mec1663 import Mec1663EC, Mec1663Protocol, FLASH_SIZE, DEFAULT_PINS, validate_jtag_pins
from app.operations import Worker
from app.transport import TransportError


class ArcBus:
    def __init__(self):
        self.commands = []
        self.memory = bytearray(b"\xff" * FLASH_SIZE)
        self.caps = "CAPS MEC1663_JTAG1"
        self.reply = "MEC16OPEN TAP=200024B1 SOC=0142 SIZE=262144 STATUS=00000000 WRITABLE=1"
        self.fault = ""
        self.closed = False

    def command(self, cmd):
        self.commands.append(cmd)
        parts = cmd.split()
        if cmd == "CAPS":
            return self.caps
        if parts[0] == "MEC16OPEN":
            return self.reply
        if cmd == "MEC16CHECK":
            return cmd + " OK"
        address = int(parts[1], 16)
        if parts[0] == "MEC16ERASE":
            assert address % 2048 == 0 and 0 <= address <= FLASH_SIZE-2048
            if self.fault == "erase":
                raise TransportError("ERR MEC16_FLASH_TIMEOUT")
            self.memory[address:address+2048] = b"\xff" * 2048
            return cmd + " OK"
        if parts[0] == "MEC16WRITE":
            assert address % 256 == 0 and len(parts[2]) == 512
            if self.fault == "write":
                raise TransportError("ERR MEC16_WRITE_VERIFY")
            data = bytes.fromhex(parts[2])
            for i, value in enumerate(data):
                self.memory[address+i] &= value
            return f"MEC16WRITE {address:06X} OK"
        if parts[0] == "MEC16READ":
            assert address % 256 == 0 and 0 <= address <= FLASH_SIZE-256
            data = bytes(self.memory[address:address+256])
            if self.fault == "verify" and address == FLASH_SIZE-256:
                data = data[:-1] + bytes([data[-1] ^ 1])
            if self.fault == "address":
                address += 256
            if self.fault == "short":
                data = data[:-1]
            return f"MEC16READ {address:06X} {data.hex().upper()}"
        raise AssertionError(cmd)

    def close(self):
        self.closed = True


class Mec1663HostTests(unittest.TestCase):
    def connect(self, bus=None, pins=DEFAULT_PINS):
        bus = bus or ArcBus()
        ec = Mec1663EC(bus, pins=pins)
        ec.enter_and_identify()
        return bus, ec

    def test_full_image_roundtrip_and_sector_boundaries(self):
        bus, ec = self.connect()
        image = bytes(range(256)) * 1024
        progress = []
        ec.prepare_destructive()
        ec.erase_flash(FLASH_SIZE, ec.protocol, lambda n, total: progress.append((n,total)))
        self.assertEqual(progress, [(n,FLASH_SIZE) for n in range(2048,FLASH_SIZE+1,2048)])
        ec.write_flash(image,ec.protocol)
        ec.verify_flash(image)
        self.assertEqual(ec.read_flash(FLASH_SIZE),image)
        self.assertEqual(bus.commands[1], "MEC16OPEN 3 2 4 5 -1")
        self.assertIn("MEC16ERASE 03F800",bus.commands)
        self.assertIn("MEC16READ 03FF00",bus.commands)

    def test_capability_gate_and_pin_validation_precede_target_access(self):
        for pins in ((3,2,4,4,-1),(3,2,4,5,3),(3,24,4,5,-1),(3,2,4,5,-2)):
            bus=ArcBus()
            with self.assertRaises(ValueError):
                self.connect(bus,pins)
            self.assertEqual(bus.commands,[])
        validate_jtag_pins(10,2,26,28,8)
        bus=ArcBus(); bus.caps="CAPS MEC_SWD1"
        with self.assertRaises(TransportError):
            self.connect(bus)
        self.assertEqual(bus.commands,["CAPS"])
        bus, _ = self.connect(pins=(3,2,4,5))
        self.assertEqual(bus.commands[-1],"MEC16OPEN 3 2 4 5 -1")

    def test_identity_size_status_and_reply_validation(self):
        for before, after in (("200024B1","02202445"),("0142","0100"),("0142","FF42"),
                              ("262144","294912"),("STATUS=00000000","STATUS=00000020"),
                              ("STATUS=00000000","STATUS=00000001"),("WRITABLE=1","WRITABLE=0")):
            bus=ArcBus(); bus.reply=bus.reply.replace(before,after)
            with self.assertRaises((FlashError,TransportError)):
                self.connect(bus)
        bus=ArcBus(); bus.reply+=" trailing"
        with self.assertRaises(TransportError):
            self.connect(bus)

    def test_boot_lock_allows_read_and_blocks_mutations(self):
        bus=ArcBus(); bus.reply=bus.reply.replace("STATUS=00000000 WRITABLE=1","STATUS=00000008 WRITABLE=0")
        _,ec=self.connect(bus)
        self.assertEqual(ec.read_flash(FLASH_SIZE),bytes(bus.memory))
        with self.assertRaises(FlashError):
            ec.prepare_destructive()
        with self.assertRaises(FlashError):
            ec.erase_flash(FLASH_SIZE,ec.protocol)
        self.assertFalse(any(c.startswith("MEC16ERASE") for c in bus.commands))

    def test_invalid_images_protocol_and_read_replies(self):
        bus,ec=self.connect()
        for length in (0,FLASH_SIZE-1,FLASH_SIZE+1,288*1024):
            with self.assertRaises(FlashError):
                ec.write_flash(b"\xff"*length,ec.protocol)
        with self.assertRaises(FlashError):
            ec.erase_flash(FLASH_SIZE,replace(ec.protocol,identity=(1,2)))
        self.assertEqual(len(bus.commands),2)
        for fault in ("short","address"):
            bus.fault=fault
            with self.assertRaises(TransportError):
                ec.read_flash(FLASH_SIZE)

    def run_worker(self, action, bus, identity=(0x0142,0x200024B1), file_size=FLASH_SIZE):
        profile=next(p for p in FAMILIES_BY_MANUFACTURER["Microchip"] if p.name=="MEC1663")
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"ec.bin"; path.write_bytes(bytes(range(256))*(file_size//256))
            worker=Worker(action,"SIMULATED",DEFAULT_PINS,profile,identity,str(path),FLASH_SIZE)
            finished,failed,phases=[],[],[]
            worker.finished.connect(lambda *args: finished.append(args))
            worker.failed.connect(failed.append); worker.phase.connect(phases.append)
            with patch("app.operations.ECTransport",return_value=bus):
                worker.run()
        return finished,failed,phases

    def test_worker_connect_and_write_do_not_use_swd_or_ite(self):
        bus=ArcBus()
        finished,failed,_=self.run_worker("connect",bus)
        self.assertFalse(failed)
        self.assertEqual(finished[0][1][0],(0x0142,0x200024B1))
        self.assertFalse(finished[0][1][1])
        self.assertEqual(bus.commands,["CAPS","MEC16OPEN 3 2 4 5 -1"])
        bus=ArcBus()
        finished,failed,phases=self.run_worker("write",bus)
        self.assertFalse(failed); self.assertEqual(len(finished),1)
        self.assertEqual(phases,["Erase","Programming","Verification"])
        self.assertTrue(bus.closed)
        first_read=next(i for i,c in enumerate(bus.commands) if c.startswith("MEC16READ"))
        last_write=max(i for i,c in enumerate(bus.commands) if c.startswith("MEC16WRITE"))
        self.assertGreater(first_read,last_write)

    def test_worker_stops_at_error_identity_change_or_wrong_file(self):
        for fault in ("erase","write","verify"):
            bus=ArcBus(); bus.fault=fault
            finished,failed,_=self.run_worker("write",bus)
            self.assertFalse(finished); self.assertEqual(len(failed),1); self.assertTrue(bus.closed)
        bus=ArcBus()
        finished,failed,_=self.run_worker("erase",bus,identity=(0x0242,0x200024B1))
        self.assertFalse(finished); self.assertTrue(failed)
        self.assertFalse(any(c.startswith("MEC16ERASE") for c in bus.commands))
        bus=ArcBus()
        finished,failed,_=self.run_worker("write",bus,file_size=FLASH_SIZE-256)
        self.assertFalse(finished); self.assertTrue(failed); self.assertEqual(bus.commands,[])
