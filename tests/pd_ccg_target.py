# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent HPI/flash model, including ROM validation and protected rows.

Wire commands follow the Infineon HPI definitions. Firmware validation uses
the CY metadata structure published by Cypress/fwupd and the IF structure in
Infineon's boot.c/boot.h; it deliberately does not import Spark's image parser.
"""
import binascii
import struct
from app.transport import TransportError


class CCGTarget:
    def __init__(self, model, *, modern=False, counters=False, mode=1):
        self.address = 0x40
        self._synchronized = True
        self.model = model
        self.row_size, self.capacity = model.row_size, model.capacity
        self.last_boot = 39
        self.start = (self.last_boot + 1) * self.row_size
        self.memory = bytearray(model.capacity)
        self.memory[:self.start] = bytes((i * 7 + 3) & 255 for i in range(self.start))
        self.initial_bootloader = bytes(self.memory[:self.start])
        self.mode, self.modern, self.counters = mode, modern, counters
        self.flash_mode = False
        self.pending = []
        self.buffer = bytearray(self.row_size)
        self.row_writes = []
        self.commands = []
        self.boot_refused = False
        self.boot_nacks = 0
        self.corrupt_address = None
        self.bad_counter = False
        self.validation_fail = False
        self.lose_write_reply = False
        self.reset_during_read = False
        self.hang = False
        for number, fw_start, rows, seq in ((1, self.start, 12, 7), (2, self.capacity // 2, 10, 3)):
            size = rows * self.row_size
            code = bytes((i * 17 + number) & 255 for i in range(size))
            self.memory[fw_start:fw_start + size] = code
            md = bytearray(self.row_size)
            if modern:
                base = self.row_size - 128
                struct.pack_into('<IIHH', md, base, fw_start, size, 0xFFFF, fw_start // self.row_size - 1)
                struct.pack_into('<I', md, base + 20, seq)
                struct.pack_into('<HHI', md, base + 84, 1, 0x4946, binascii.crc32(code) & 0xFFFFFFFF)
            else:
                base = self.row_size - 64
                md[base] = (-sum(code)) & 255
                struct.pack_into('<IH', md, base + 1, fw_start + 0xE1, fw_start // self.row_size - 1)
                struct.pack_into('<I', md, base + 9, size)
                struct.pack_into('<H', md, base + 22, 0x4359)
                struct.pack_into('<I', md, base + 28, seq)
            address = self.metadata_address(number)
            self.memory[address:address + self.row_size] = md

    def metadata_address(self, number):
        return self.capacity - number * self.row_size

    def valid(self, number):
        addr = self.metadata_address(number)
        if self.modern:
            base = addr + self.row_size - 128
            fw_start, size = struct.unpack_from('<II', self.memory, base)
            signature = struct.unpack_from('<H', self.memory, base + 86)[0]
            checksum = struct.unpack_from('<I', self.memory, base + 88)[0]
            if signature != 0x4946:
                return False
        else:
            base = addr + self.row_size - 64
            fw_start = (struct.unpack_from('<H', self.memory, base + 5)[0] + 1) * self.row_size
            size = struct.unpack_from('<I', self.memory, base + 9)[0]
            if struct.unpack_from('<H', self.memory, base + 22)[0] != 0x4359:
                return False
            checksum = self.memory[base]
        if not self.start <= fw_start < fw_start + size <= self.capacity - 2 * self.row_size:
            return False
        body = self.memory[fw_start:fw_start + size]
        return ((binascii.crc32(body) & 0xFFFFFFFF) == checksum if self.modern else
                (sum(body) + checksum) & 255 == 0)

    def sequence(self, number):
        if not self.valid(number):
            return 0
        offset = self.row_size - 128 + 20 if self.modern else self.row_size - 64 + 28
        return struct.unpack_from('<I', self.memory, self.metadata_address(number) + offset)[0]

    def read_register(self, reg, count, width=2):
        assert width == 2 and 1 <= count <= 64
        if self.boot_nacks:
            self.boot_nacks -= 1
            raise TransportError('ERR ADDRESS_NACK')
        if reg == 0:
            return bytes([0x80 | self.mode])
        if reg == 2:
            return b'\x99\xA1'  # An ID outside any model-specific allowlist.
        if reg == 4:
            return struct.pack('<H', self.last_boot)
        if reg == 6:
            return bytes([bool(self.pending)])
        if reg == 0x10:
            return bytes(range(count))
        if reg == 0x7E:
            assert self.pending
            return bytes([self.pending[0], 1 if self.pending[0] == 0x80 else 0])
        if 0x200 <= reg < 0x200 + self.row_size:
            return bytes(self.buffer[reg - 0x200:reg - 0x200 + count])
        raise AssertionError(f'Unexpected HPI read {reg:04X}/{count}')

    def write_register(self, reg, data, width=2):
        assert width == 2 and len(data) + width <= 64
        self.commands.append((reg, bytes(data)))
        if reg == 6:
            self.pending.pop(0)
        elif reg == 7:
            assert data == b'J'
            if self.boot_refused:
                self.pending.append(5)
            else:
                self.mode, self.flash_mode = 0, False
                self.boot_nacks = 2
                self.pending.append(0x80)
        elif reg == 0x0A:
            self.flash_mode = data == b'P'
            self.pending.append(2)
        elif 0x200 <= reg < 0x200 + self.row_size:
            offset = reg - 0x200
            self.buffer[offset:offset + len(data)] = data
        elif reg == 0x0B:
            self.pending.append(2 if self.valid(data[0]) and not self.validation_fail else 8)
        elif reg == 0x0C:
            assert data[0] == ord('F') and len(data) == 4
            assert self.flash_mode
            address = int.from_bytes(data[2:], 'little') * self.row_size
            if address < self.start or address + self.row_size > self.capacity:
                self.pending.append(9)
                return
            if self.hang:
                return
            if data[1] == 0:
                if self.reset_during_read:
                    self.pending.append(0x80)
                    return
                self.buffer[:] = self.memory[address:address + self.row_size]
                self.pending.append(3)
            elif data[1] == 1:
                if self.mode != 0:
                    self.pending.append(9)
                    return
                content = bytearray(self.buffer)
                if self.counters and address in (self.metadata_address(1), self.metadata_address(2)):
                    number = 1 if address == self.metadata_address(1) else 2
                    sequence = (self.sequence(3 - number) + 1) & 0xFFFFFFFF
                    offset = self.row_size - 128 + 20 if self.modern else self.row_size - 64 + 28
                    struct.pack_into('<I', content, offset, sequence + int(self.bad_counter))
                self.memory[address:address + self.row_size] = content
                self.row_writes.append((address, bytes(content)))
                if self.corrupt_address == address:
                    self.memory[address] ^= 1
                if self.lose_write_reply:
                    self._synchronized = False
                    raise TransportError('Timeout USB CDC; command outcome is unknown')
                self.pending.append(2)
            else:
                raise AssertionError('Unknown HPI flash subcommand')
        else:
            raise AssertionError(f'Unexpected HPI write {reg:04X}')
