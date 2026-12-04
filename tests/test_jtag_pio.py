# SPDX-License-Identifier: GPL-2.0-or-later
"""Execute the firmware's encoded PIO program in a small instruction interpreter.

Check scan clocks and sampled data against wire-level expectations. This does
not emulate DMA arbitration, GPIO propagation or the physical target.
"""
from collections import deque
from pathlib import Path
import re
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "firmware/jtag.pio"


def load_program():
    code, labels = [], {}
    for raw in SOURCE.read_text().splitlines():
        line = raw.split(";", 1)[0].strip()
        if not line or line.startswith("."):
            continue
        if line.endswith(":"):
            labels[line[:-1]] = len(code)
        else:
            match = re.fullmatch(r"(.+?)\s+side ([01])(?: \[(\d+)\])?", line)
            if not match:
                raise AssertionError(line)
            code.append((match[1].strip(), int(match[2]), int(match[3] or 0)+1))
    header = SOURCE.with_suffix(".pio.h").read_text()
    body = header.split("mec_jtag_instructions[] = {", 1)[1].split("};", 1)[0]
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.S)
    words = [int(token.strip(), 16) for token in body.split(",") if token.strip()]
    decoded = []
    for word in words:
        major, arg, value = word >> 13, (word >> 5) & 7, word & 31
        if major == 4 and arg in (1, 5) and value == 0:
            op = "pull block" if arg == 5 else "push block"
        elif major == 3 and arg in (0, 1):
            op = f"out {('pins', 'x')[arg]}, {value or 32}"
        elif major == 2 and arg == 0:
            op = f"in pins, {value or 32}"
        elif major == 0 and arg == 2:
            op = "jmp x-- " + next(name for name, addr in labels.items() if addr == value)
        else:
            raise AssertionError(f"Unsupported PIO word {word:04x}")
        decoded.append((op, (word >> 12) & 1, ((word >> 8) & 15) + 1))
    if decoded != code:
        raise AssertionError("jtag.pio.h does not match jtag.pio")
    return decoded, labels


def run_pio(frames, tms_pin, tdi_pin, input_bits):
    code, labels = load_program()
    fifo = deque()
    for count, tms, tdi in frames:
        fifo.append(count-1)
        fifo.extend((((tms>>i)&1)<<tms_pin)|(((tdi>>i)&1)<<tdi_pin) for i in range(count))
    input_bits = iter(input_bits)
    pc = x = osr = isr = level = pins = cycle = sample = 0
    clocks, outputs, pushes = [], [], []
    for _ in range(10000):
        op, side, duration = code[pc]
        if side and not level:
            clocks.append(cycle)
            outputs.append(((pins>>tms_pin)&1,(pins>>tdi_pin)&1))
            sample = next(input_bits)
        level = side
        target = (pc+1) % len(code)
        if op == "pull block":
            if not fifo:
                assert level == 0
                return clocks, outputs, pushes
            osr = fifo.popleft()
        elif op == "out x, 32":
            x, osr = osr, 0
        elif op == "out pins, 32":
            pins, osr = osr, 0
        elif op == "in pins, 1":
            isr = (isr>>1)|(sample<<31)
        elif op.startswith("jmp x-- "):
            if x:
                target = labels[op.split()[-1]]
            x = (x-1)&0xffffffff
        elif op == "push block":
            pushes.append(isr)
            isr = 0
        else:
            raise AssertionError(op)
        cycle += duration
        pc = target
    raise AssertionError("PIO program did not stop at an empty FIFO")


class JtagPioTests(unittest.TestCase):
    def test_exact_scan_lengths_bit_order_and_clock_period(self):
        frames = [(1,1,0),(4,9,10),(16,0x8001,0x5a6c),(32,0x80000000,0x12345678)]
        for pins in ((3,4),(26,8),(0,28)):
            expected, bits, received = [], [], []
            for count, tms, tdi in frames:
                expected += [((tms>>i)&1,(tdi>>i)&1) for i in range(count)]
                value = 0xa59c07b3 & ((1<<count)-1)
                bits += [(value>>i)&1 for i in range(count)]
                received.append(value)
            clocks, outputs, pushes = run_pio(frames, *pins, bits)
            self.assertEqual(outputs, expected)
            self.assertEqual([word>>(32-frame[0]) for word,frame in zip(pushes,frames)],received)
            start = 0
            for count, _, _ in frames:
                scan = clocks[start:start+count]
                self.assertTrue(all(b-a == 6 for a,b in zip(scan,scan[1:])))
                start += count
            self.assertEqual(len(clocks),sum(f[0] for f in frames))
