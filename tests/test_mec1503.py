# SPDX-License-Identifier: GPL-2.0-or-later
import json
import struct
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from app.ec import FlashError
from app.mec import MecEC
from app.mec1503 import Mec1503EC
from app.mec_image import (ImageLayout, CAPSULE_GUID, crc8, normalise_image,
                           parse_header, parse_mec1503_file, prepare_mec1503_image)
from app.mec_models import MEC_MODELS, MecSelection
from app.models import FAMILIES_BY_MANUFACTURER
from app.operations import Worker
from app.transport import TransportError
from test_mec import MecBus

DEFAULT_LAYOUT = ImageLayout(192, 0x38000)


def ec_image(version=b"OEM_TEST", layout=DEFAULT_LAYOUT, padded=None):
    image = bytearray(b"\xff"*(padded or layout.span))
    image[:160] = b"\x00"*160
    image[:5] = b"PHCM\x01"
    image[6] = 128 if layout.encrypted else 0
    struct.pack_into("<IIH", image, 8, 0xe0000, 0xe0101, layout.length//64)
    struct.pack_into("<I", image, 20, layout.payload)
    image[160:layout.payload] = b"\x5c"*(layout.payload-160)
    image[layout.payload:layout.end] = bytes((i % 251 for i in range(layout.end-layout.payload)))
    image[layout.payload+16:layout.payload+24] = version
    return bytes(image)


def capsule(image):
    data = bytearray(0x338+len(image)+256)
    data[:16] = CAPSULE_GUID
    struct.pack_into("<III", data, 16, 0x50, 0x50000, len(data))
    data[0x318:0x31c] = b"_EC\x01"
    struct.pack_into("<II", data, 0x31c, len(image)+0x120, len(image))
    data[0x338:0x338+len(image)] = image
    return bytes(data)


def flash_dump(first, second=None, offsets=(0x1000, 0xc0000)):
    data = bytearray(b"\xa5"*(32*1024*1024))
    data[:12] = b"\xff"*12
    for i, image in enumerate((first,) if second is None else (first, second)):
        value = (offsets[i] >> 8).to_bytes(3, "little")
        data[4*i:4*i+4] = value+bytes([crc8(value)])
        data[offsets[i]:offsets[i]+len(image)] = image
    return bytes(data)


class AutoBus(MecBus):
    def __init__(self, layouts=(DEFAULT_LAYOUT, DEFAULT_LAYOUT)):
        self.layouts = layouts
        super().__init__(next(m for m in MEC_MODELS if m.name == "MEC1503"), sum(l.span for l in layouts))
        self.caps = "CAPS MEC_SWD1 MEC1503_AUTO2"
        self.capacity = 32*1024*1024
        self.offsets = (0x1000, 0xc0000)[:len(layouts)]
        self.backend = "SAF"
        self.writable = True

    def command(self, cmd):
        if cmd.startswith("MEC3OPEN"):
            self.commands.append(cmd)
            if self.reply_override is not None:
                return self.reply_override
            reply = f"MEC3OPEN DPIDR=2BA01477 SOC={self.soc:08X} CAPACITY={self.capacity} COUNT={len(self.layouts)}"
            for i in range(2):
                if i < len(self.layouts):
                    l = self.layouts[i]
                    reply += f" BASE{i}={self.offsets[i]:08X} SPAN{i}={l.span} PAYLOAD{i}={l.payload} LENGTH{i}={l.length} FLAGS{i}={128 if l.encrypted else 0:02X}"
                else:
                    reply += f" BASE{i}=00000000 SPAN{i}=0 PAYLOAD{i}=0 LENGTH{i}=0 FLAGS{i}=00"
            return reply+f" SIZE={self.size} BACKEND={self.backend} WRITABLE={int(self.writable)}"
        headers = []
        if cmd.startswith("MECERASE"):
            base = 0
            for l in self.layouts:
                headers.append((base, bytes(self.memory[base:base+160])))
                base += l.span
        answer = super().command(cmd)
        for base, header in headers:
            self.memory[base:base+160] = header
        if cmd.startswith(("MECREAD", "MECWRITE")):
            parts = answer.split()
            parts[1] = f"{int(parts[1], 16):08X}"
            if cmd.startswith("MECREAD") and self.fault == "verify":
                last = sum(l.span for l in self.layouts[:-1])+self.layouts[-1].end-1
                address = int(parts[1], 16)
                if address <= last < address+256:
                    page = bytearray.fromhex(parts[2]); page[last-address] ^= 1
                    parts[2] = page.hex().upper()
            return " ".join(parts)
        return answer


class Mec1503ImageTests(unittest.TestCase):
    def test_known_boot_tag_checksums(self):
        self.assertEqual(crc8(bytes.fromhex("100000")), 0xf7)
        self.assertEqual(crc8(bytes.fromhex("000c00")), 0xa9)
        self.assertEqual(crc8(b"\0\0\0"), 0x55)

    def test_microchip_generator_headers_match_independent_expected_geometry(self):
        data = json.loads((Path(__file__).parent/"fixtures/mec1503_image_evidence.json").read_text())
        for case in data["cases"]:
            layout = parse_header(bytes.fromhex(case["header_hex"]))
            self.assertEqual((layout.payload, layout.length, layout.end, layout.encrypted),
                             (case["payload_offset"], case["payload_length"], case["image_end"], case["encrypted"]))

    def test_any_oem_variable_sizes_gaps_encrypted_and_single_images(self):
        for layout in (DEFAULT_LAYOUT, ImageLayout(192, 8192), ImageLayout(4096, 32768), ImageLayout(192, 16384, True)):
            source = ec_image(b"OTHEROEM", layout)
            image = prepare_mec1503_image(source)
            self.assertEqual(len(image), layout.span)
            self.assertEqual(image[:160], source[:160])
            self.assertEqual(image[160:layout.payload], b"\xff"*(layout.payload-160))
            self.assertEqual(image[layout.payload:layout.end], source[layout.payload:layout.end])
            self.assertEqual(parse_header(image), layout)

    def test_single_file_expands_only_to_matching_detected_images(self):
        image = ec_image()
        expected = normalise_image(image)*2
        self.assertEqual(prepare_mec1503_image(image, (DEFAULT_LAYOUT,)*2), expected)
        with self.assertRaises(ValueError):
            prepare_mec1503_image(image, (DEFAULT_LAYOUT, ImageLayout(192, 8192)))

    def test_distinct_images_with_different_sizes_and_legacy_padding(self):
        first = ec_image(b"N32HT53W", padded=256*1024)
        second = ec_image(b"ACME0001", ImageLayout(192, 8192))
        expected = normalise_image(first)+normalise_image(second)
        for source in (first+second, flash_dump(first, second)):
            self.assertEqual(prepare_mec1503_image(source), expected)
        legacy = first+ec_image(b"N32HT52W", padded=256*1024)
        self.assertEqual(len(prepare_mec1503_image(legacy)), 2*DEFAULT_LAYOUT.span)

    def test_capsule_is_only_an_input_adapter(self):
        image = ec_image()
        self.assertEqual(prepare_mec1503_image(capsule(image)), normalise_image(image))

    def test_flash_offsets_above_16_mib_and_256_byte_alignment(self):
        image = ec_image()
        data = flash_dump(image, image, (0x1100300, 0x1c00700))
        self.assertEqual(prepare_mec1503_image(data), normalise_image(image)*2)

    def test_one_missing_or_duplicate_tag_and_optional_map(self):
        image = ec_image()
        data = bytearray(flash_dump(image))
        expected = normalise_image(image)
        self.assertEqual(prepare_mec1503_image(bytes(data)), expected)
        data[4:8] = data[:4]
        self.assertEqual(prepare_mec1503_image(bytes(data)), expected)
        data[8:12] = bytes.fromhex("100000f7")
        self.assertEqual(prepare_mec1503_image(bytes(data)), expected)

    def test_erased_firmware_retains_headers_and_remains_restorable(self):
        source = bytearray(normalise_image(ec_image()))
        source[192:DEFAULT_LAYOUT.end] = b"\xff"*(DEFAULT_LAYOUT.end-192)
        self.assertEqual(prepare_mec1503_image(bytes(source)), source)
        with self.assertRaises(ValueError):
            prepare_mec1503_image(b"\xff"*(512*1024))

    def test_bad_headers_limits_overlap_and_truncation_rejected(self):
        good = ec_image()
        for offset, value in ((0, 0), (4, 2), (8, 1), (12, 0), (17, 255), (20, 0)):
            data = bytearray(good)
            data[offset] = value
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                prepare_mec1503_image(bytes(data))
        with self.assertRaises(ValueError):
            prepare_mec1503_image(good[:DEFAULT_LAYOUT.end-1])
        data = bytearray(flash_dump(good, good))
        tag = (0x2000 >> 8).to_bytes(3, "little")
        data[4:8] = tag+bytes([crc8(tag)])
        with self.assertRaises(ValueError):
            prepare_mec1503_image(bytes(data))

    def test_payload_patches_and_non_vector_entry_do_not_require_oem_signature_text(self):
        data = bytearray(ec_image())
        data[192:204] = b"\x99"*12
        self.assertEqual(prepare_mec1503_image(bytes(data))[192:204], b"\x99"*12)

    def test_bad_capsule_and_unrelated_bios_rejected_before_target_access(self):
        good = capsule(ec_image())
        for data in (good[:100], good[:-1], b"BIOS"*100):
            with self.assertRaises(ValueError):
                prepare_mec1503_image(data)
        for offset in (0, 16, 24, 0x318, 0x31c, 0x320):
            data = bytearray(good)
            data[offset] ^= 1
            with self.assertRaises(ValueError):
                prepare_mec1503_image(bytes(data))


class Mec1503HostTests(unittest.TestCase):
    def connect(self, bus=None):
        bus = bus or AutoBus()
        ec = Mec1503EC(bus)
        ec.enter_and_identify()
        return bus, ec

    def test_saf_spi_variable_image_count_and_all_operations(self):
        for layouts in ((DEFAULT_LAYOUT,), (DEFAULT_LAYOUT, ImageLayout(192, 8192)), (ImageLayout(4096, 8192, True),)):
            for backend in ("SAF", "SPI"):
                bus = AutoBus(layouts)
                bus.backend = backend
                _, ec = self.connect(bus)
                image = b"".join(normalise_image(ec_image(layout=l)) for l in layouts)
                self.assertEqual(bus.commands, ["CAPS", "MEC3OPEN 3 2"])
                ec.prepare_destructive()
                ec.erase_flash(bus.size, ec.protocol)
                self.assertEqual(sum(c.startswith("MECERASE") for c in bus.commands),
                                 sum((l.end+4095)//4096-l.payload//4096 for l in layouts))
                ec.write_flash(image, ec.protocol)
                ec.verify_flash(image)
                self.assertEqual(ec.read_flash(bus.size), image)

    def test_capability_gate_and_manual_regions_blocked_before_target_access(self):
        for caps in ("CAPS MEC_SWD1", "CAPS MEC1503_AUTO1", "", "BAD MEC1503_AUTO2"):
            bus = AutoBus(); bus.caps = caps
            with self.assertRaises(TransportError):
                self.connect(bus)
            self.assertEqual(bus.commands, ["CAPS"])
        bus = AutoBus()
        for selection in (MecSelection("dedicated"), MecSelection("region", 0, 0, 524288)):
            with self.assertRaises(ValueError):
                Mec1503EC(bus, selection=selection)
        with self.assertRaises(ValueError):
            MecEC(bus, "MEC1503").enter_and_identify()
        self.assertEqual(bus.commands, [])

    def test_invalid_identity_geometry_bounds_and_total_rejected(self):
        for key, value in (("soc", 0x00233401), ("soc", 0x002014ff), ("capacity", 1),
                           ("capacity", 256*1024*1024), ("offsets", (0, 0xc0000)),
                           ("offsets", (0x1000, 0x2000)), ("offsets", (0x1000, 32*1024*1024)),
                           ("offsets", (0x1001, 0xc0000)), ("size", 524288)):
            bus = AutoBus(); setattr(bus, key, value)
            with self.subTest(key=key), self.assertRaises(FlashError):
                self.connect(bus)
        bus = AutoBus(); bus.reply_override = "MEC3OPEN"
        with self.assertRaises(TransportError):
            self.connect(bus)

    def test_changed_mapping_and_readonly_block_mutations(self):
        bus, ec = self.connect(); old = ec.protocol
        bus.offsets = (0x1100000, 0x1c00000)
        ec.enter_and_identify()
        self.assertNotEqual(old.identity, ec.identity)
        with self.assertRaises(FlashError):
            ec.erase_flash(bus.size, old)
        with self.assertRaises(FlashError):
            ec.write_flash(b"\xff"*bus.size, replace(ec.protocol, backend="SPI"))
        bus.writable = False
        ec.enter_and_identify()
        self.assertEqual(ec.read_flash(bus.size), bytes(bus.memory))
        with self.assertRaises(FlashError):
            ec.prepare_destructive()
        self.assertFalse(any(c.startswith(("MECERASE", "MECWRITE")) for c in bus.commands))

    def worker(self, data, bus=None, expected=None):
        bus = bus or AutoBus()
        if expected is None:
            _, ec = self.connect(bus); expected = ec.identity; bus.commands.clear()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"ec.bin"; path.write_bytes(data)
            profile = FAMILIES_BY_MANUFACTURER["Microchip"][0]
            worker = Worker("write", "SIMULATED", (3, 2), profile, expected, str(path), bus.size)
            done, failed, phases = [], [], []
            worker.finished.connect(lambda *args: done.append(args))
            worker.failed.connect(failed.append); worker.phase.connect(phases.append)
            with patch("app.operations.ECTransport", return_value=bus) as usb:
                worker.run()
            return bus, done, failed, phases, usb.call_count

    def test_worker_accepts_raw_backup_capsule_and_flash_dump(self):
        image, other = ec_image(), ec_image(b"SECOND00")
        for data, expected in ((image, normalise_image(image)*2), (capsule(image), normalise_image(image)*2),
                               (image+other, normalise_image(image)+normalise_image(other)),
                               (flash_dump(image, other), normalise_image(image)+normalise_image(other))):
            bus, done, failed, phases, calls = self.worker(data)
            self.assertEqual(failed, []); self.assertEqual(len(done), 1)
            self.assertEqual(phases, ["Erase", "Programming", "Verification"])
            self.assertEqual(bytes(bus.memory), expected)
            self.assertTrue(bus.closed); self.assertEqual(calls, 1)
            self.assertEqual(sum(c.startswith("MECERASE") for c in bus.commands), bus.size//4096)

    def test_worker_preflight_stops_bad_file_wrong_target_and_wrong_size_before_erase(self):
        bus, done, failed, phases, calls = self.worker(b"wrong")
        self.assertEqual((bus.commands, done, phases, calls), ([], [], [], 0))
        self.assertEqual(len(failed), 1)
        for data, identity in ((ec_image(), (0, 0)), (ec_image(layout=ImageLayout(192, 8192)), None)):
            bus, done, failed, phases, _ = self.worker(data, expected=identity)
            self.assertFalse(done or phases); self.assertEqual(len(failed), 1)
            self.assertFalse(any(c.startswith("MECERASE") for c in bus.commands))
            self.assertTrue(bus.closed)

    def test_worker_stops_at_first_fault_and_closes(self):
        for fault in ("erase", "write", "verify", "short", "address"):
            bus = AutoBus(); bus.fault = fault
            bus, done, failed, phases, _ = self.worker(ec_image(), bus)
            self.assertFalse(done); self.assertEqual(len(failed), 1); self.assertTrue(bus.closed)
            if fault == "erase":
                self.assertEqual(phases, ["Erase"])
                self.assertEqual(sum(c.startswith("MECERASE") for c in bus.commands), 1)
            if fault == "write":
                self.assertEqual(phases, ["Erase", "Programming"])
                self.assertEqual(sum(c.startswith("MECWRITE") for c in bus.commands), 1)
