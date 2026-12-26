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
        self.protocol = model.protocol if model else "ti4cc"
        self.transfer_size = size

    def stage(self, name, operation):
        self.phase.emit(name)
        self.transfer.emit(0, self.transfer_size)
        return operation()

    def _prepare_image(self):
        """Check size and read the complete input before opening USB."""
        if self.action == "pd_connect":
            return None
        if self.protocol == "st_nvm":
            STNVMDevice.validate_range(self.size)
        elif self.protocol == "ccg_hpi":
            if self.size != self.model.capacity:
                raise PDError("Capacity does not match the selected CCG model")
        else:
            PDDevice.validate_range(self.size)

        if self.action != "pd_write":
            return None
        image = Path(self.image_path).read_bytes()
        if not self._valid_image_size(len(image)):
            raise PDError(f"Image has {len(image)} bytes; selected flash size is {self.size} bytes")
        self.status.emit(f"Image SHA-256: {hashlib.sha256(image).hexdigest()}")
        return image

    def _valid_image_size(self, length):
        if length == self.size:
            return True
        if self.protocol != "ccg_hpi":
            return False
        if self.memory_range:
            return length == self.memory_range[1]
        # With no selected region, check row alignment now and the layout on connect.
        return self.memory_range is None and 0 < length <= self.size and length % self.model.row_size == 0

    def _device(self, bus):
        if self.protocol == "ccg_hpi":
            return CCGDevice(bus, self.model)
        if self.protocol == "st_nvm":
            return STNVMDevice(bus, self.model)
        return PDDevice(bus)

    def _identify(self, pd):
        identity = pd.identify() if self.protocol == "ti4cc" else pd.connect()
        if self.expected is not None and identity.fingerprint != self.expected.fingerprint:
            raise PDError("Connected controller changed; identify it again before continuing")
        if self.protocol == "ccg_hpi":
            if self.memory_range is not None and self.memory_range != (pd.start, pd.size):
                raise PDError("CCG firmware region changed; connect again before continuing")
            self.transfer_size = pd.size
        return identity

    def _erase_or_write(self, pd, identity, bus, image):
        ccg = self.protocol == "ccg_hpi"
        if ccg:
            if image is not None:
                image, _slots = pd.check_image(image)
            self.status.emit("Entering CCG bootloader; the bootloader region is preserved")
            identity = pd.prepare_write()

        # Confirm read access before changing any flash contents.
        pd.read_block(pd.start if ccg else 0)
        self._erase_started = True
        self.stage("Erase", lambda: pd.erase_flash(self.size, self.transfer.emit))
        if image is not None:
            self.stage("Programming", lambda: pd.write_flash(image, self.transfer.emit))
            expected = image
        else:
            expected = bytes(pd.size) if ccg else b"\xff" * self.size
        self.stage("Verification", lambda: pd.verify_flash(expected, self.transfer.emit))

        if not ccg:
            return identity
        if image is not None:
            pd.validate_firmware()
        if pd.has_sequence_updates:
            self.status.emit("Controller-generated metadata sequence counters verified; all remaining firmware-region bytes match")
        self.status.emit("CCG remains in bootloader mode. Power-cycle after restoring firmware to start the application.")
        return PDConnection(identity, bus.address, pd.start, pd.size)

    def _execute(self, pd, bus, image):
        identity = self._identify(pd)
        ccg = self.protocol == "ccg_hpi"
        if self.action == "pd_connect":
            start = pd.start if ccg else 0
            pd.read_block(start)
            size = pd.size if ccg else None
            if self.protocol == "st_nvm":
                size = STNVMDevice.SIZE
            return PDConnection(identity, bus.address, start, size)
        if self.action == "pd_read":
            if ccg:
                self.status.emit(f"HPI firmware region: 0x{pd.start:08X}-0x{self.model.capacity - 1:08X}; bootloader excluded")
            data = self.stage("Read", lambda: pd.read_flash(self.size, self.transfer.emit))
            self.status.emit(f"Read SHA-256: {hashlib.sha256(data).hexdigest()}")
            return (identity, data, pd.start) if ccg else (identity, data)
        if self.action in ("pd_write", "pd_erase"):
            return self._erase_or_write(pd, identity, bus, image)
        raise ValueError(f"Unknown PD action: {self.action}")

    @Slot()
    def run(self):
        self._erase_started = False
        try:
            image = self._prepare_image()
            transport = PDTransport if self.protocol == "ti4cc" else PDRegisterTransport
            with transport(self.port, self.pins, self.address) as bus:
                pd = self._device(bus)
                try:
                    result = self._execute(pd, bus, image)
                finally:
                    if self.protocol != "ti4cc":
                        pd.finish()
            self.finished.emit(self.action, result)
        except Exception as exc:
            error = str(exc)
            if self._erase_started:
                error = "Flash operation stopped after erase began. Restore a complete image before powering off. " + error
            self.failed.emit(error)
