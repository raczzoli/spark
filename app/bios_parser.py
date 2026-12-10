# SPDX-License-Identifier: GPL-2.0-or-later
"""Read-only adapter for uefi_firmware. Run in the bounded worker process."""
from __future__ import annotations

import contextlib
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import struct
import uuid

from .bios import BiosTree, Node, Span, MAX_INPUT, MAX_STORAGE, MAX_NODES, MAX_DEPTH


@dataclass
class Buffer:
    data: bytes
    span: Span


class ParserLog:
    """The engine can be very verbose on malformed files. Retain a bounded sample."""
    def __init__(self):
        self.text = ""

    def write(self, text):
        self.text += text[:max(0, 12000 - len(self.text))]
        return len(text)

    def flush(self):
        pass


def _bytes(value):
    return bytes(value) if isinstance(value, (bytes, bytearray, memoryview)) else None


def _raw(obj):
    if type(obj).__name__ == "FirmwareCapsule" and hasattr(obj, "_data"):
        return bytes(obj._data[:obj.image_size])
    if type(obj).__name__ == "PFSSection" and hasattr(obj, "section_data"):
        # The engine releases the original buffer after slicing these exact parts.
        return b"".join(bytes(part) for part in (obj.header, obj.section_data,
                        obj.rsa1.data, obj.pmim.data, obj.rsa2.data))
    for attr in ("_data", "_body", "data", "section_data"):
        data = _bytes(getattr(obj, attr, None))
        if data is not None:
            return data
    return None


def _text(value):
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    return re.sub(r"[\x00-\x1f\x7f]", "", str(value or ""))[:200]


class TreeBuilder:
    def __init__(self, path: Path, directory: Path, data: bytes):
        self.tree = BiosTree(path.name, len(data), hashlib.sha256(data).hexdigest())
        self.storage = (directory / "data.bin").open("wb")
        self.used = 0
        self.seen = set()
        self.limited = False
        self.original = self.store(data, "Original file", 0)
        self.add(None, path.name, "Input image", self.original)

    def warn(self, text):
        if text not in self.tree.warnings and len(self.tree.warnings) < 30:
            self.tree.warnings.append(text)

    def store(self, data, space="Extracted data", source_offset=None):
        if self.used + len(data) > MAX_STORAGE:
            raise ValueError("Extracted data exceeds 512 MiB. Load a smaller region separately.")
        span = Span(self.used, len(data), source_offset, space)
        self.storage.write(data)
        self.used += len(data)
        return Buffer(data, span)

    def slice(self, buffer, start, size):
        span = buffer.span
        return Buffer(buffer.data[start:start + size], Span(
            span.offset + start, size,
            span.source_offset + start if span.source_offset is not None else None, span.space))

    def locate(self, data, scope, hint=None):
        if scope is not None:
            if hint is not None and 0 <= hint <= len(scope.data) - len(data):
                if scope.data[hint:hint + len(data)] == data:
                    return self.slice(scope, hint, len(data))
            if data == scope.data:
                return scope
            if data:
                offset = scope.data.find(data)
                # Byte matching alone cannot disambiguate identical sibling blobs.
                if offset >= 0 and scope.data.find(data, offset + 1) < 0:
                    return self.slice(scope, offset, len(data))
        return self.store(data)

    def add(self, parent, name, kind, buffer=None, **kwargs):
        if len(self.tree.nodes) >= MAX_NODES:
            raise ValueError("The image contains more than 20,000 components. Load a smaller region separately.")
        node = Node(len(self.tree.nodes), parent, _text(name), _text(kind),
                    buffer.span if buffer else None, **kwargs)
        self.tree.nodes.append(node)
        return node

    def adapt(self, obj, parent, scope, depth=0):
        if obj is None or id(obj) in self.seen:
            return
        self.seen.add(id(obj))
        if depth >= MAX_DEPTH:
            self.warn("Nested analysis stopped at 48 levels; enclosing binary data is retained.")
            return
        cls = type(obj).__name__
        children = [child for child in getattr(obj, "objects", ()) if child is not None]
        if cls in ("MultiObject", "MultiVolumeContainer"):
            # These parser containers can hold discontiguous bytes, so are groups only.
            if cls == "MultiVolumeContainer":
                scope = self.locate(bytes(obj.data), scope)
            for child in children:
                self.adapt(child, parent, scope, depth + 1)
            if cls == "MultiVolumeContainer" and obj.size < len(obj.data):
                self.add(parent, "Trailing data", "Raw data", self.slice(scope, obj.size, len(obj.data) - obj.size))
            return
        raw = _raw(obj)
        hint = None
        extent = getattr(obj, "parsed_extent", None)
        if extent:
            hint = extent[0]
        elif cls == "PaddingObject":
            hint = obj.offset
        elif cls == "CPDEntry":
            hint = obj.offset
        buffer = self.locate(raw, scope, hint) if raw is not None else None
        attrs = getattr(obj, "attrs", None) or {}
        kind = {"FirmwareVolume": "UEFI volume", "FirmwareFileSystem": "Firmware filesystem",
                "FirmwareFile": "Firmware file", "FirmwareFileSystemSection": "Section",
                "CompressedSection": "Compression body", "GuidDefinedSection": "GUID-defined body",
                "RawObject": "Raw data", "AutoRawObject": "Raw data", "PaddingObject": "Padding / data",
                "FirmwareCapsule": "UEFI capsule", "PFSFile": "PFS file", "PFSSection": "PFS section",
                "PFSPartitionedSection": "Partitioned PFS", "DellUpdateBinary": "Dell update package",
                "PFHeader": "Dell HDR", "PFRegion": "HDR region", "MeContainer": "Intel ME container",
                "CPDEntry": "CPD entry", "CPDManifestHeader": "CPD manifest",
                "NVARVariableStore": "NVAR variable store", "NVARVariable": "NVAR variable"}.get(
                    cls, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", cls))
        subtype = _text(attrs.get("type_name", ""))
        if subtype:
            kind += " · " + subtype
        name = _text(getattr(obj, "name", None))
        guid = _text(getattr(obj, "guid_label", ""))
        if not guid and isinstance(getattr(obj, "uuid", None), bytes) and len(obj.uuid) == 16:
            guid = str(uuid.UUID(bytes_le=obj.uuid))
        if cls == "FirmwareVolume":
            name = "Firmware volume"
        elif cls == "FirmwareFileSystemSection":
            name = name or subtype or "Section"
        if cls == "FirmwareFile":
            names = [getattr(child, "name", None) for child in children
                     if getattr(child, "type", None) == 0x15]
            name = _text(next((n for n in names if n), name))
        name = name or guid or kind
        node = self.add(parent, name, kind, buffer, guid=guid)
        declared = getattr(obj, "size", None)
        if isinstance(declared, int) and raw is not None and declared > len(raw) and cls in (
                "FirmwareVolume", "FirmwareFile", "FirmwareFileSystemSection"):
            node.note = f"Truncated: header declares {declared} bytes; only {len(raw)} are available."
            self.warn("Some components are truncated. Export preserves the available bytes.")

        body = _bytes(getattr(obj, "data", None))
        if cls == "FirmwareCapsule" and raw is not None:
            body = raw[obj.header_size:]
        if cls.startswith("PFS"):
            body = _bytes(getattr(obj, "section_data", None)) or body
        child_scope = buffer or scope
        child_parent = node.id
        if body is not None and body != raw:
            body_hint = None
            if cls == "FirmwareVolume":
                body_hint = obj.hdrlen
            elif cls == "FirmwareFile":
                body_hint = obj.header_size
            elif cls == "FirmwareFileSystemSection":
                body_hint = 8 if obj.large_header else 4
            elif cls == "PFSSection":
                body_hint = obj.HEADER_SIZE
            elif cls == "FirmwareCapsule":
                body_hint = obj.header_size
            is_decoded = (cls == "CompressedSection" and obj.type != 0 and body is not None) or (
                cls == "GuidDefinedSection" and hasattr(obj, "subtype"))
            if is_decoded:
                child_scope = self.store(body, "Decompressed data")
            else:
                child_scope = self.locate(body, buffer, body_hint)
            if child_scope.span.space != (buffer.span.space if buffer else "") or is_decoded:
                decoded = self.add(node.id, "Decompressed data" if is_decoded else "Extracted payload",
                                   "Decoded buffer" if is_decoded else "Payload", child_scope,
                                   note="Offsets in this buffer do not refer to the original input file.")
                child_parent = decoded.id
            else:
                node.body = child_scope.span
        if cls == "DellUpdateBinary" and getattr(obj, "pfs", None) is not None:
            child_scope = self.store(bytes(obj.pfs.data), "Decompressed data")
            child_parent = self.add(node.id, "Decompressed PFS", "Decoded buffer", child_scope,
                                    note="Offsets in this buffer do not refer to the original input file.").id
        for child in children:
            scope_for_child = child_scope
            if cls == "PFSSection" and child in (obj.rsa1, obj.pmim, obj.rsa2):
                scope_for_child = buffer
                if not child.data:
                    continue
            self.adapt(child, child_parent, scope_for_child, depth + 1)
        # Preserve unparsed tails explicitly as well as inside the enclosing node.
        tail = _bytes(getattr(obj, "overflow_data", None))
        if tail:
            self.add(node.id, "Unparsed tail / padding", "Raw data", self.locate(
                tail, buffer, len(raw) - len(tail) if raw is not None else None))

    def parse_region(self, scope, parent):
        from uefi_firmware import AutoParser
        from uefi_firmware.uefi import MultiVolumeContainer
        self.seen.clear()
        parser = AutoParser(scope.data)
        result = None
        try:
            result = parser.parse()
        except Exception as error:
            result = parser.firmware
            self.warn(f"Part of the image could not be parsed ({type(error).__name__}); enclosing data is retained.")
        if result is None:
            # Raw dumps often begin before their first volume.
            container = MultiVolumeContainer(scope.data)
            if container.has_indexes():
                try:
                    container.process()
                except Exception as error:
                    self.warn(f"Volume analysis stopped ({type(error).__name__}); enclosing data is retained.")
                if container.objects:
                    result = container
        if result is not None:
            self.adapt(result, parent, scope)
            return parser.type() if parser.type() != "unknown" else "UEFI volumes"
        return None

    def intel_regions(self):
        """Decode the descriptor's actual region table, including optional regions.

        Region numbers/bit fields and table boundaries follow Intel IFD layouts
        documented by coreboot ifdtool. No chipset/EC/PD content is guessed.
        """
        data = self.original.data
        if len(data) < 4096 or data[16:20] != b"\x5a\xa5\xf0\x0f":
            return False
        map0, map1 = struct.unpack_from("<II", data, 20)
        start = ((map0 >> 16) & 255) * 16
        boundaries = [(map0 & 255) * 16, (map1 & 255) * 16,
                      ((map1 >> 16) & 255) * 16, 0xEFC]
        ends = [offset for offset in boundaries if start < offset <= 4096]
        if start < 32 or not ends:
            return False
        count = min(16, (min(ends) - start) // 4)
        if count < 5:
            return False
        names = {0: "Flash descriptor", 1: "BIOS", 2: "Intel ME", 3: "GbE",
                 4: "Platform data", 5: "Device expansion 1", 6: "Secondary BIOS",
                 8: "EC", 9: "Device expansion 2", 10: "Intel IE",
                 11: "10GbE 0", 12: "10GbE 1", 15: "PTT"}
        ranges = []
        for i in range(count):
            value, = struct.unpack_from("<I", data, start + i * 4)
            base, end = (value & 0x7FFF) * 4096, (((value >> 16) & 0x7FFF) + 1) * 4096
            if base >= end or (i and value == 0) or value == 0xFFFFFFFF:
                continue
            if base >= len(data):
                self.warn(f"Region {i} lies outside the input file; no bytes are available.")
                continue
            if any(base < b and end > a for a, b in ranges):
                self.warn(f"Region {i} overlaps another descriptor region; check the image layout.")
            ranges.append((base, min(end, len(data))))
            scope = self.slice(self.original, base, min(end, len(data)) - base)
            node = self.add(0, names.get(i, f"Region {i}"), "Flash region", scope)
            if end > len(data):
                node.note = f"Truncated: region ends at 0x{end:X}, beyond the input file."
                self.warn("Some descriptor regions are truncated; only available bytes can be exported.")
            if i != 0:
                self.parse_region(scope, node.id)
        cursor = 0
        for start, end in sorted(ranges):
            if cursor < start:
                self.add(0, f"Unmapped data at 0x{cursor:X}", "Raw data",
                         self.slice(self.original, cursor, start - cursor))
            cursor = max(cursor, end)
        if cursor < len(data):
            self.add(0, f"Unmapped data at 0x{cursor:X}", "Raw data",
                     self.slice(self.original, cursor, len(data) - cursor))
        return bool(ranges)


def analyze(path: Path, directory: Path):
    if not path.is_file():
        raise ValueError("Select a local BIOS file.")
    if path.stat().st_size > MAX_INPUT:
        raise ValueError("The file exceeds 128 MiB. Load a smaller firmware image or region.")
    with path.open("rb") as source:
        data = source.read(MAX_INPUT + 1)
    if not data:
        raise ValueError("The selected file is empty.")
    if len(data) > MAX_INPUT:
        raise ValueError("The file exceeds 128 MiB.")
    builder = TreeBuilder(path, directory, data)
    log = ParserLog()
    try:
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            if builder.intel_regions():
                builder.tree.format = "Intel flash image"
            else:
                builder.tree.format = builder.parse_region(builder.original, 0) or "Raw binary"
        builder.tree.format = {"UEFIFirmwareVolume": "UEFI firmware image",
                               "UEFICapsule": "UEFI capsule", "EFICapsule": "EFI capsule",
                               "AptioSignedCapsule": "AMI signed capsule",
                               "AptioUnsignedCapsule": "AMI capsule",
                               "DellPFS": "Dell PFS", "IntelME": "Intel ME image"}.get(
                                   builder.tree.format, builder.tree.format)
        if len(builder.tree.nodes) == 1:
            builder.add(0, "Unrecognized data", "Raw data", builder.original,
                        note="No supported structure was found. The original bytes remain exportable.")
        from .bios_regions import identify_regions
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            identify_regions(builder)
        if log.text.strip():
            clean = re.sub(r"\x1b\[[0-9;]*m", "", log.text)
            builder.warn("Parser messages: " + " ".join(clean.split())[:1800])
        builder.tree.save(directory)
        return builder.tree
    finally:
        builder.storage.close()
