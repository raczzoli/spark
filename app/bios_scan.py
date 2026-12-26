# SPDX-License-Identifier: GPL-2.0-or-later
"""Walk nested firmware containers and publish the most specific exportable regions."""
from collections import Counter, deque
import hashlib
from pathlib import Path

from .bios import Buffer, programming_image, read_span
from .bios_ami import raw_areas as ami_raw_areas
from .bios_compal import ec_records
from .bios_containers import ami_components, dell_biosguard_image, dell_streams
from .bios_regions import (
    Region, capsule_header, ccg_images, contains, ene_images, hp_ec_images,
    iflash_records, insyde_fdm_regions, intel_descriptor, ite_bounded_size,
    ite_images, microchip_flash_images, microchip_images, package_role,
    pfs_payloads, pfs_records, subspan,
)

MAX_REGIONS = 128
MAX_SCANS = 256
REGION_ORDER = {role: index for index, role in enumerate((
    "SPI flash", "BIOS", "Secondary BIOS", "EC", "USB-PD",
    "Intel ME / CSME", "Thunderbolt", "GbE", "Flash descriptor",
))}


def _key(span):
    return span.offset, span.size


def _crosses_boundary(span, bound):
    a, b = span.offset, bound.offset
    if span.source_offset is not None and bound.source_offset is not None:
        a, b = span.source_offset, bound.source_offset
    return max(a, b) < min(a + span.size, b + bound.size) and not contains(bound, span)


class RegionScan:
    """One bounded scan. All offsets are in the builder's file-backed storage."""

    def __init__(self, builder):
        self.builder = builder
        self.tree = builder.tree
        self.root = self.tree.nodes[0].span
        self.directory = Path(builder.storage.name).parent
        self.pending = deque()
        self.found = []
        self.capsules = []
        self.container_scopes = set()
        self.bounded_images = set()
        self.boundaries = {}
        self.ec_carriers = set()
        self.package_bounds = {}

    def run(self):
        self._enqueue(self.root)
        if self.tree.format == "Raw binary":
            self.bounded_images.add(_key(self.root))
        for node in self.tree.nodes:
            if node.kind == "UEFI capsule" and node.body:
                self._capsule(node)
            self._enqueue_node(node)

        scanned = set()
        while self.pending and len(scanned) < MAX_SCANS:
            span, decode = self.pending.popleft()
            if _key(span) in scanned:
                continue
            scanned.add(_key(span))
            self._scan_span(span, decode)
        self._publish(self._select())

    def _enqueue(self, span, decode=False):
        if span is not None and span.size:
            self.pending.append((span, decode))

    def _enqueue_node(self, node):
        if node.kind in ("Decoded buffer", "Payload") and node.span:
            self._enqueue(node.span)
        if (node.kind.casefold() in ("section · raw", "firmware file · raw") and node.body and
                ite_bounded_size(node.body.size)):
            self.bounded_images.add(_key(node.body))
            self._enqueue(node.body)

    def _add(self, region):
        if len(self.found) < MAX_REGIONS * 4:
            self.found.append(region)

    def _capsule(self, node):
        self.builder.storage.flush()
        self.capsules.append(node.body)
        descriptor = intel_descriptor(read_span(self.directory, node.body), node.body)
        # A capsule can update an EC, PD, or another device; the container
        # alone says nothing about the payload's role.
        if descriptor or any(n.kind == "UEFI volume" for n in self.tree.descendants(node.id)):
            role = "SPI flash" if descriptor else "BIOS"
            self._add(Region(role, "UEFI capsule payload", node.body,
                            "Payload bounded by the capsule header and declared image size; "
                            "contains an Intel descriptor or parsed UEFI firmware volumes.", 3))
        self._enqueue(node.body)

    def _scan_span(self, span, decode):
        self.builder.storage.flush()
        data = read_span(self.directory, span)
        descriptor = intel_descriptor(data, span)
        payloads = list(pfs_payloads(data, span))
        for payload in payloads:
            self.package_bounds[_key(payload.span)] = payload.span
        self._compal_images(data, span, descriptor)
        self._ami_raw_images(data, span)
        self._dell_containers(data, span)
        self._ami_components(data, span)
        if decode:
            before = len(self.tree.nodes)
            self.builder.parse_region(Buffer(data, span), 0)
            for node in self.tree.nodes[before:]:
                self._enqueue_node(node)

        for region in descriptor:
            self._add(region)
        self._controller_images(data, span)
        for kind, records in (("iflash", iflash_records(data, span)),
                              ("pfs", pfs_records(data, span, payloads)),
                              ("hfdm", insyde_fdm_regions(data, span))):
            for region in records:
                self._package_region(region, kind, data, span)
        if not descriptor and span == self.root:
            self._root_image(data, span)

    def _compal_images(self, data, span, descriptor):
        for carrier, relative, size in ec_records(data):
            area = subspan(span, relative, size)
            mapped = subspan(span, carrier, int.from_bytes(data[carrier + 20:carrier + 22], 'little') * 4096)
            if any(r.role == 'EC' and r.span.offset == mapped.offset and not contains(r.span, mapped)
                   for r in descriptor):
                continue
            blob = data[relative:relative + size]
            images = list(ene_images(blob, area, bounded=True))
            images.extend(ite_images(blob, area, bounded=True))
            if len(images) == 1 and images[0].span == area:
                region = images[0]
                region.priority = 5
                region.evidence = ('Compal EC-ROM directory: complete entry table, unique IDs, '
                                   'nonoverlapping ranges and declared total extent validated. '
                                   'ECBIN address and length delimit this image separately from '
                                   'fan tables and other controller firmware. ' + region.evidence)
                self._add(region)
                self.ec_carriers.add(span.offset + carrier)

    def _ami_raw_images(self, data, span):
        for relative, size, evidence in ami_raw_areas(data):
            if not ite_bounded_size(size):
                continue
            area = subspan(span, relative, size)
            payload = data[relative:relative + size]
            # A ROM-layout raw area reserves space but does not declare an EC
            # image length. Keep a more precise CRC extent when one is known.
            images = list(ite_images(payload, area, bounded=True, preserve_payload=False))
            images.extend(ene_images(payload, area, bounded=True))
            for region in images:
                region.evidence = evidence + " " + region.evidence
                self._add(region)

    def _dell_containers(self, data, span):
        for relative, decoded in dell_streams(data):
            marker = (span.offset + relative, 'dell')
            if marker in self.container_scopes:
                continue
            self.container_scopes.add(marker)
            buffer = self.builder.store(decoded, "Decompressed Dell PFS")
            self.builder.add(0, "Dell PFS", "Decoded buffer", buffer,
                             note="Dell firmware envelope: matching header/footer lengths and XOR checksums, "
                                  "complete zlib stream and PFS CRC-32 verified.")
            self._enqueue(buffer.span, True)
            if span == self.root:
                self.tree.format = "Dell firmware package"

    def _ami_components(self, data, span):
        for component_index, component in enumerate(ami_components(data)):
            marker = (span.offset + component.package_start, component_index, 'ami')
            if marker in self.container_scopes:
                continue
            self.container_scopes.add(marker)
            buffer = (self.builder.slice(Buffer(data, span), component.offset, len(component.data))
                      if component.offset is not None else
                      self.builder.store(component.data, "Reassembled AMI component"))
            self.builder.add(0, component.name, "Payload", buffer, note=component.evidence)
            self.bounded_images.add(_key(buffer.span))
            self.boundaries[_key(buffer.span)] = (span, 'ami')
            role = "EC" if component.parameter.upper() == "/EC" else package_role(component.name)
            # Individual BIOS_FV_* files are pieces of an update, not complete BIOS images.
            if role and role != "BIOS" and component.data[:2] not in (b'MZ', b'VZ'):
                self._add(Region(role, "AMI BIOS Guard component", buffer.span, component.evidence, 4))
            self._enqueue(buffer.span)
            if span == self.root and component.package_start == 0:
                self.tree.format = "AMI BIOS Guard package"
                if not any(r.role == "BIOS update package" for r in self.found):
                    self._add(Region("BIOS update package", "AMI BIOS Guard package",
                                    subspan(span, 0, component.package_end),
                                    "Original signed update container. Its data components are parsed separately; "
                                    "this container is not a standalone chip image.", 3))

    def _controller_images(self, data, span):
        bounded = _key(span) in self.bounded_images
        for images in (
            microchip_images(data, span),
            microchip_flash_images(data, span, bounded=bounded),
            hp_ec_images(data, span),
            ite_images(data, span, bounded=bounded, preserve_payload=span != self.root),
            ene_images(data, span, bounded=bounded),
            ccg_images(data, span, bounded=bounded),
        ):
            for region in images:
                self._add(region)

    def _package_region(self, region, kind, data, span):
        display_region = region
        if region.role == "BIOS":
            start = region.span.offset - span.offset
            payload = data[start:start + region.span.size]
            if kind == "pfs" and payload.startswith(b"PFS.HDR."):
                rebuilt = dell_biosguard_image(payload)
                if rebuilt:
                    image, evidence = rebuilt
                    buffer = self.builder.store(image, "Reassembled BIOS Guard region")
                    self.builder.add(0, "BIOS", "Decoded buffer", buffer, note=evidence)
                    self._add(Region("BIOS", "Dell BIOS Guard region", buffer.span, evidence, 4))
                    self._enqueue(buffer.span, True)
                    return
                region.role = "BIOS update package"
                region.evidence += " Nested update container; not a standalone chip image."

            if region.role == "BIOS" and intel_descriptor(payload, region.span):
                # Decode the underlying image but label the whole wrapper as SPI.
                display_region = Region("SPI flash", region.format, region.span, region.evidence, region.priority)
        self._add(display_region)
        self.bounded_images.add(_key(region.span))
        if kind != "pfs":
            self.boundaries[_key(region.span)] = (span, kind)
        self._enqueue(region.span, region.role == "BIOS")

    def _root_image(self, data, span):
        if self.tree.format in ("UEFI firmware image", "UEFI volumes"):
            capsule = capsule_header(data)
            if capsule:
                self.tree.format = 'UEFI update capsule'
                self._add(Region('BIOS update package', 'UEFI update capsule', span,
                                f'EFI capsule header: {capsule[0]} bytes; exact declared image size and flags validated. '
                                'Contains parsed UEFI volumes and may contain several firmware components. '
                                'This export retains the update container; it is not a complete SPI chip image.', 1))
            else:
                self._add(Region("BIOS", "UEFI firmware image", span,
                                "Complete input image containing parsed UEFI firmware volumes.", 1))
        elif self.tree.format == "Intel ME image":
            self._add(Region("Intel ME / CSME", "Intel ME image", span,
                            "Intel ME container recognized by its firmware parser.", 3))

    def _select(self):
        selected = []
        for region in sorted(self.found, key=lambda r: (-r.priority, -r.span.size)):
            if (region.role == 'EC' and region.format == 'Intel flash descriptor' and
                    region.span.offset in self.ec_carriers):
                # The descriptor's EC storage contains a parsed component directory.
                # Show its controller image, not the directory plus unrelated data.
                continue
            if region.role == 'USB-PD' and region.priority < 4:
                # A whole-flash candidate cannot borrow bytes from adjacent PFS
                # records, signatures or headers to fill a missing bootloader.
                if any(_crosses_boundary(region.span, bound) for bound in self.package_bounds.values()):
                    continue
            if region.role == "BIOS" and region.priority == 1 and any(r.role == "BIOS" for r in selected):
                continue
            prior = next((r for r in selected if r.role == region.role and contains(r.span, region.span)), None)
            if prior:
                if (prior.format in ("Intel flash descriptor", "Insyde Flash Device Map",
                                     "AMI BIOS Guard component", "Dell PFS payload") and
                        region.role in ("EC", "USB-PD") and region.priority < prior.priority):
                    prior.format = (region.format if prior.format != "Intel flash descriptor"
                                    else prior.format + " · " + region.format)
                    prior.evidence += " Contained image validation: " + region.evidence
                continue
            selected.append(region)
        if not selected:
            selected = [Region("Capsule payload", "UEFI capsule payload", span,
                               "Payload bounded by the capsule header. Its firmware role was not identified.")
                        for span in self.capsules]
        if not selected:
            selected.append(Region("Unidentified image", "Raw binary", self.root,
                                   "No supported region or controller-image format was identified. "
                                   "This does not establish whether EC or USB-PD firmware is absent."))
        return sorted(selected, key=lambda r: (REGION_ORDER.get(r.role, 99), r.span.offset))

    def _publish(self, selected):
        counts, sequence = Counter(r.role for r in selected), Counter()
        self.tree.regions = []
        identical = {}
        self.builder.storage.flush()
        hashes = [hashlib.sha256(read_span(self.directory, r.span)).hexdigest() for r in selected[:MAX_REGIONS]]
        label_hashes, label_sequence = {}, Counter()
        for region, digest in zip(selected, hashes):
            label_hashes.setdefault((region.role, region.label), set()).add(digest)
        for region, digest in zip(selected, hashes):
            sequence[region.role] += 1
            name = region.role + (f" {sequence[region.role]}" if counts[region.role] > 1 else "")
            display_name = name + (" · " + region.label if region.label else "")
            label_key = (region.role, region.label)
            if region.label and len(label_hashes[label_key]) > 1:
                label_sequence[label_key] += 1
                display_name += f" · variant {label_sequence[label_key]}"
            duplicate = identical.get((region.role, region.span.size, digest))
            if duplicate:
                display_name += " (identical payload)"
                region.evidence += (f' Payload is byte-for-byte identical to {duplicate}. '
                                    'Its separate location/target is preserved.')
            else:
                identical[(region.role, region.span.size, digest)] = name
            # This is a byte-for-byte reference into the cached input/decompressed
            # buffer, not a reconstruction or a programming operation.
            node = self.builder.add(0, name, region.format, Buffer(b"", region.span), note=region.evidence,
                                    display_name=display_name)
            if _key(region.span) in self.boundaries:
                node.boundary, node.boundary_kind = self.boundaries[_key(region.span)]
            if region.role in ("EC", "USB-PD"):
                program = programming_image(self.directory, node)
                node.programming, node.programming_note = program.available, program.description
            self.tree.regions.append(node.id)
        missing = [role for role in ("EC", "USB-PD") if not counts[role]]
        if missing:
            self.builder.warn("No recognized " + " or ".join(missing) + " firmware payload was identified; "
                              "it may be absent, stored separately, or use an unsupported format.")
        if len(selected) > MAX_REGIONS or self.pending:
            self.builder.warn("Region analysis reached its component limit; enclosing image data remains available.")
