# SPDX-License-Identifier: GPL-2.0-or-later
"""File-backed BIOS tree and lossless exports. No device access or image editing."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
from pathlib import Path
import re
import zipfile

MAX_INPUT = 128 * 1024 * 1024
MAX_STORAGE = 512 * 1024 * 1024
MAX_EXPORT = 1024 * 1024 * 1024
MAX_NODES = 20000
MAX_DEPTH = 48
ENGINE = "uefi_firmware 1.17"


@dataclass
class Span:
    offset: int
    size: int
    source_offset: int | None
    space: str = "Original file"


@dataclass
class Buffer:
    data: bytes
    span: Span


@dataclass
class Node:
    id: int
    parent: int | None
    name: str
    kind: str
    span: Span | None = None
    body: Span | None = None
    guid: str = ""
    note: str = ""
    display_name: str = ""
    programming: bool = False
    programming_note: str = ""
    boundary: Span | None = None
    boundary_kind: str = ""


@dataclass
class BiosTree:
    source_name: str
    source_size: int
    sha256: str
    format: str = "Raw binary"
    nodes: list[Node] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # Internal parsing nodes are kept for analysis; these IDs are the exported
    # user-facing hardware/firmware regions. None denotes a legacy raw tree.
    regions: list[int] | None = None

    def save(self, directory: Path):
        (directory / "tree.json").write_text(
            json.dumps(asdict(self), ensure_ascii=True), encoding="utf-8")

    @classmethod
    def load(cls, directory: Path):
        raw = json.loads((directory / "tree.json").read_text(encoding="utf-8"))
        nodes = []
        storage_size = (directory / "data.bin").stat().st_size
        if len(raw["nodes"]) > MAX_NODES:
            raise ValueError("The result contains too many components.")
        for i, item in enumerate(raw.pop("nodes")):
            if item["id"] != i or (item["parent"] is not None and not 0 <= item["parent"] < i):
                raise ValueError("Invalid component tree.")
            for key in ("span", "body", "boundary"):
                if item.get(key) is not None:
                    span = Span(**item[key])
                    if span.offset < 0 or span.size < 0 or span.offset + span.size > storage_size:
                        raise ValueError("Incomplete component data.")
                    item[key] = span
            nodes.append(Node(**item))
        regions = raw.get("regions")
        if regions is not None and (not isinstance(regions, list) or not regions or
                any(type(i) is not int or not 0 < i < len(nodes) or
                    nodes[i].span is None or nodes[i].span.size <= 0 for i in regions) or
                len(set(regions)) != len(regions)):
            raise ValueError("Invalid firmware region list.")
        return cls(**raw, nodes=nodes)

    def descendants(self, node_id: int):
        selected = {node_id}
        for node in self.nodes:
            if node.id == node_id or node.parent in selected:
                selected.add(node.id)
                yield node


def safe_name(name: str, length=40):
    # IDs prefix directories, avoiding Windows device names and case collisions.
    clean = re.sub(r"[^a-zA-Z0-9._ -]", "_", name).strip(" ._")
    return (clean or "component")[:length].rstrip(" .")


def size_text(size: int):
    if size < 1024:
        return f"{size} B"
    for divisor, unit in ((1024 ** 3, "GiB"), (1024 ** 2, "MiB"), (1024, "KiB")):
        if size >= divisor:
            return f"{size / divisor:.1f} {unit}"


def read_span(directory: Path, span: Span, limit: int | None = None):
    length = span.size if limit is None else min(span.size, limit)
    with (directory / "data.bin").open("rb") as stream:
        stream.seek(span.offset)
        data = stream.read(length)
    if len(data) != length:
        raise ValueError("Component data is incomplete. Reload the BIOS file.")
    return data


def _copy_span(stream, target, span):
    stream.seek(span.offset)
    remaining = span.size
    digest = hashlib.sha256()
    while remaining:
        block = stream.read(min(remaining, 1024 * 1024))
        if not block:
            raise ValueError("Component data is incomplete. Reload the BIOS file.")
        target.write(block)
        digest.update(block)
        remaining -= len(block)
    return digest.hexdigest()


def export_bin(directory: Path, tree: BiosTree, node_id: int, destination: Path, body=False):
    node = tree.nodes[node_id]
    span = node.body if body else node.span
    if span is None:
        raise ValueError("This item has no binary data.")
    with (directory / "data.bin").open("rb") as source, destination.open("wb") as target:
        _copy_span(source, target, span)


def programming_image(directory: Path, node: Node):
    from .bios_programming import ProgrammingImage, controller_role, inspect_image, verified_boundary
    if node.span is None or node.span.size > 1024 * 1024:
        return ProgrammingImage(False, "This region does not have a supported complete EC/USB-PD flash layout.")
    data = read_span(directory, node.span)
    result = inspect_image(data, controller_role(node.name))
    if not result.available and verified_boundary(directory, node, data):
        result = inspect_image(data, controller_role(node.name), bounded=True)
    return result


def export_programming_bin(directory: Path, tree: BiosTree, node_id: int, destination: Path):
    if tree.regions is None or node_id not in tree.regions:
        raise ValueError("Select an identified EC or USB-PD region.")
    result = programming_image(directory, tree.nodes[node_id])
    if not result.available:
        raise ValueError(result.description)
    export_bin(directory, tree, node_id, destination)


def export_rebuilt_bin(directory: Path, tree: BiosTree, node_id: int, base: Path, destination: Path):
    from .bios_rebuild import can_rebuild, rebuild
    from .bios_programming import controller_role
    if tree.regions is None or node_id not in tree.regions:
        raise ValueError('Select an identified EC or USB-PD component.')
    node = tree.nodes[node_id]
    if node.span is None or node.span.size > 1024 * 1024:
        raise ValueError('This component has no supported reconstruction layout.')
    if destination.resolve() == base.resolve() or (destination.exists() and destination.samefile(base)):
        raise ValueError('Choose a different destination to preserve the base chip dump.')
    if not 0 < base.stat().st_size <= 1024 * 1024:
        raise ValueError('The base must be a complete controller flash dump, at most 1 MiB.')
    component = read_span(directory, node.span)
    if not can_rebuild(component, controller_role(node.name)):
        raise ValueError('This component has no supported reconstruction layout.')
    with base.open('rb') as stream:
        original = stream.read(1024 * 1024 + 1)
    result = rebuild(component, original, controller_role(node.name))
    # No output is opened until both inputs, their mapping and the result pass.
    destination.write_bytes(result)


def export_zip(directory: Path, tree: BiosTree, node_id: int, destination: Path, *, programming=False):
    from .bios_programming import controller_role
    region_export = tree.regions is not None and (node_id == 0 or node_id in tree.regions)
    nodes = ([tree.nodes[i] for i in tree.regions] if node_id == 0 and tree.regions is not None
             else [tree.nodes[node_id]] if tree.regions is not None and node_id in tree.regions
             else list(tree.descendants(node_id)))
    total = sum(span.size for n in nodes for span in (n.span, n.body) if span)
    if total > MAX_EXPORT:
        raise ValueError("This export exceeds 1 GiB of binary data. Export individual regions separately.")
    paths, records, depths, excluded = {}, [], {}, []
    for node in nodes:
        depths[node.id] = depths.get(node.parent, 0) + 1
    # Deep UEFI trees must still unzip on Windows. The manifest retains full names.
    segment_length = max(3, min(40, 210 // max(depths.values()) - 1))

    def segment(node):
        number, identifier = node.id, ""
        while number:
            number, digit = divmod(number, 36)
            identifier = "0123456789abcdefghijklmnopqrstuvwxyz"[digit] + identifier
        identifier = identifier or "0"
        room = segment_length - len(identifier) - 1
        return identifier + ("_" + safe_name(node.name, room) if room > 0 else "")

    with (directory / "data.bin").open("rb") as source, zipfile.ZipFile(
            destination, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as archive:
        for node in nodes:
            part = safe_name(node.name, 70) if region_export else segment(node)
            paths[node.id] = (paths[node.parent] + "/" if node.parent in paths else "") + part
            record = {k: getattr(node, k) for k in ("id", "parent", "name", "display_name", "kind", "guid", "note",
                                                   "programming", "programming_note")}
            record["files"] = {}
            if programming and controller_role(node.name):
                result = programming_image(directory, node)
                record.update(programming=result.available, programming_note=result.description)
                if not result.available:
                    excluded.append(f"{node.display_name or node.name}: {result.description}")
                    records.append(record)
                    continue
            for key, span in (("node", node.span), ("body", node.body)):
                if span is None:
                    continue
                path = paths[node.id] + "/" + (part if region_export else key) + ".bin"
                with archive.open(path, "w", force_zip64=True) as target:
                    checksum = _copy_span(source, target, span)
                record["files"][key] = {"path": path, "size": span.size,
                                       "source_offset": span.source_offset,
                                       "space": span.space, "sha256": checksum}
            records.append(record)
        if programming:
            archive.writestr("EXPORT.txt",
                "EC/USB-PD BINs in this archive have a recognized zero-based flash image layout.\n"
                "Match the board, controller and flash capacity before programming.\n"
                "Other regions (BIOS/ME/etc.) retain their extracted region bounds.\n"
                "No headers are stripped and no bytes are added to reach a chip size.\n\n"
                "Controller components without an established complete flash layout are omitted:\n" +
                ("\n\n".join(excluded) if excluded else "None.") + "\n")
        archive.writestr("tree.json", json.dumps({
            "schema": 1, "engine": ENGINE, "source_name": tree.source_name,
            "source_size": tree.source_size, "source_sha256": tree.sha256,
            "format": tree.format, "selected_root": node_id,
            "scope": "regions" if region_export else "internal tree",
            "export_mode": "programming" if programming else "original components",
            "warnings": tree.warnings, "nodes": records,
        }, ensure_ascii=True, indent=2))


def hex_preview(data: bytes, base=0):
    lines = []
    for offset in range(0, len(data), 16):
        row = data[offset:offset + 16]
        hexadecimal = " ".join(f"{byte:02X}" for byte in row)
        ascii_text = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in row)
        lines.append(f"{base + offset:08X}  {hexadecimal:<47}  {ascii_text}")
    return "\n".join(lines)
