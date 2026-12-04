# SPDX-License-Identifier: GPL-2.0-or-later
"""PD operations on the shared USB worker, including complete verification."""
import hashlib
from pathlib import Path
from PySide6.QtCore import QObject, Signal, Slot
from .pd import PDTransport, PDDevice, PDConnection, PDError
from .pd_i2c import PDRegisterTransport
from .pd_ccg import CCGDevice
from .pd_st import STNVMDevice


class PDWorker(QObject):
    finished = Signal(str, object)
    failed = Signal(str)
    phase = Signal(str)
    transfer = Signal(object, object)
    status = Signal(str)

    def __init__(self, action, port, pins, address, size, expected=None, image_path=None, model=None, memory_range=None):
        super().__init__()
        self.action, self.port, self.pins = action, port, pins
        self.address, self.size = address, size
        self.expected, self.image_path = expected, image_path
        self.model = model
        self.memory_range = memory_range

    def stage(self, name, operation):
        self.phase.emit(name)
        self.transfer.emit(0, getattr(self, "transfer_size", self.size))
        return operation()

    @Slot()
    def run(self):
        destructive = False
        try:
            protocol = self.model.protocol if self.model else "ti4cc"
            if self.action != "pd_connect":
                if protocol == "st_nvm":
                    STNVMDevice.validate_range(self.size)
                elif protocol == "ccg_hpi":
                    if self.size != self.model.capacity:
                        raise PDError("Capacity does not match the selected CCG model")
                else:
                    PDDevice.validate_range(self.size)
            image = None
            if self.action == "pd_write":
                image = Path(self.image_path).read_bytes()
                sizes = (self.size, self.memory_range[1]) if protocol == "ccg_hpi" and self.memory_range else (self.size,)
                unknown_region = protocol == "ccg_hpi" and self.memory_range is None and 0 < len(image) <= self.size and len(image) % self.model.row_size == 0
                if len(image) not in sizes and not unknown_region:
                    raise PDError(f"Image has {len(image)} bytes; selected flash size is {self.size} bytes")
                self.status.emit(f"Image SHA-256: {hashlib.sha256(image).hexdigest()}")
            transport = PDTransport if protocol == "ti4cc" else PDRegisterTransport
            with transport(self.port, self.pins, self.address) as bus:
                pd = (CCGDevice(bus, self.model) if protocol == "ccg_hpi" else
                      STNVMDevice(bus, self.model) if protocol == "st_nvm" else PDDevice(bus))
                try:
                    identity = pd.identify() if protocol == "ti4cc" else pd.connect()
                    if self.expected is not None and identity.fingerprint != self.expected.fingerprint:
                        raise PDError("Connected controller changed; identify it again before continuing")
                    if protocol == "ccg_hpi":
                        if self.memory_range is not None and self.memory_range != (pd.start, pd.size):
                            raise PDError("CCG firmware region changed; connect again before continuing")
                        self.transfer_size = pd.size
                    if self.action == "pd_connect":
                        start = pd.start if protocol == "ccg_hpi" else 0
                        pd.read_block(start)
                        result = PDConnection(identity, bus.address, start,
                                              pd.size if protocol == "ccg_hpi" else
                                              STNVMDevice.SIZE if protocol == "st_nvm" else None)
                    elif self.action == "pd_read":
                        if protocol == "ccg_hpi":
                            self.status.emit(f"HPI firmware region: 0x{pd.start:08X}-0x{self.model.capacity - 1:08X}; bootloader excluded")
                        data = self.stage("Read", lambda: pd.read_flash(self.size, self.transfer.emit))
                        self.status.emit(f"Read SHA-256: {hashlib.sha256(data).hexdigest()}")
                        result = (identity, data, pd.start) if protocol == "ccg_hpi" else (identity, data)
                    elif self.action in ("pd_write", "pd_erase"):
                        if protocol == "ccg_hpi":
                            if image is not None:
                                image, _slots = pd.check_image(image)
                            self.status.emit("Entering CCG bootloader; the bootloader region is preserved")
                            identity = pd.prepare_write()
                        # Confirm read access before changing any flash contents.
                        pd.read_block(pd.start if protocol == "ccg_hpi" else 0)
                        destructive = True
                        self.stage("Erase", lambda: pd.erase_flash(self.size, self.transfer.emit))
                        if image is not None:
                            self.stage("Programming", lambda: pd.write_flash(image, self.transfer.emit))
                        self.stage("Verification", lambda: pd.verify_flash(
                            image if image is not None else bytes(pd.size) if protocol == "ccg_hpi"
                            else b"\xff" * self.size, self.transfer.emit))
                        if protocol == "ccg_hpi":
                            if image is not None:
                                pd.validate_firmware()
                            if pd._sequence_updates:
                                self.status.emit("Controller-generated metadata sequence counters verified; all remaining firmware-region bytes match")
                            self.status.emit("CCG remains in bootloader mode. Power-cycle after restoring firmware to start the application.")
                            result = PDConnection(identity, bus.address, pd.start, pd.size)
                        else:
                            result = identity
                    else:
                        raise ValueError(f"Unknown PD action: {self.action}")
                finally:
                    if protocol != "ti4cc":
                        pd.finish()
            self.finished.emit(self.action, result)
        except Exception as exc:
            prefix = "Flash operation stopped after erase began. Restore a complete image before powering off. " if destructive else ""
            self.failed.emit(prefix + str(exc))
