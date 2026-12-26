# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the frozen file worker, including native decompression and ZIP export."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _check_compressed_image(root, worker):
    from uefi_firmware import efi_compressor
    from tests.bios_fixtures import (ccg_image, fdm_image, firmware_file, hp_ec_image, ite_image,
                                    microchip_v0_image, nds32_image, section, volume, tagged_microchip_image)
    images = {"EC 1": ite_image(127 * 1024, mirror_kib=127),
              "EC 2": bytes(microchip_v0_image()), "EC 3": nds32_image(),
              "EC 4": hp_ec_image(), "USB-PD": ccg_image()}
    payload = b""
    for name, data in images.items():
        if name == "EC 3":
            data = fdm_image([(0x4000, data, 1)])
        payload += bytes(-len(payload) % 4) + section(data)
    compressed = efi_compressor.EfiCompress(payload, len(payload))
    data = volume([firmware_file([section(struct.pack("<IB", len(payload), 1) + compressed, 1)])], size=65536)
    images = {"BIOS": data, **images}
    source = root / "fixture.bin"
    source.write_bytes(data)
    worker("analyze", source=str(source))
    tree = json.loads((root / "tree.json").read_text(encoding="utf-8"))
    if [tree["nodes"][i]["name"] for i in tree["regions"]] != list(images):
        raise RuntimeError("Frozen BIOS worker did not identify BIOS/multiple EC/USB-PD regions")
    decoded = next(n for n in tree["nodes"] if n["kind"] == "Decoded buffer")
    span = decoded["span"]
    storage = (root / "data.bin").read_bytes()
    if storage[span["offset"]:span["offset"] + span["size"]] != payload or span["source_offset"] is not None:
        raise RuntimeError("Frozen BIOS worker decompression mismatch")
    output = root / "export.zip"
    worker("zip", node=0, destination=str(output))
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("Frozen BIOS worker wrote an invalid ZIP")
        manifest = json.loads(archive.read("tree.json"))
        if len(manifest["nodes"]) != len(images) or manifest["scope"] != "regions":
            raise RuntimeError("Frozen BIOS ZIP must contain only major firmware regions")
        for record in manifest["nodes"]:
            if archive.read(record["files"]["node"]["path"]) != images[record["name"]]:
                raise RuntimeError("Frozen BIOS region export changed payload bytes")
    if source.read_bytes() != data:
        raise RuntimeError("Frozen BIOS worker changed the input file")
    # Only the complete 192 KiB NDS32 image is a controller chip BIN.
    # Short mirrors, PHCM/HP components and a CCG image without bootloader
    # must remain outside the programming archive.
    worker('program_zip', node=0, destination=str(output))
    with zipfile.ZipFile(output) as archive:
        manifest = json.loads(archive.read('tree.json'))
        for record in manifest['nodes']:
            expected = record['name'] in ('BIOS', 'EC 3')
            if bool(record['files']) != expected:
                raise RuntimeError('Frozen programming ZIP incorrectly includes/excludes a component')
        if archive.read('EC 3/EC 3.bin') != images['EC 3']:
            raise RuntimeError('Frozen programming BIN changed source bytes')
    ec_node = next(n for n in tree['nodes'] if n['name'] == 'EC 3')
    worker('program_bin', node=ec_node['id'], destination=str(root / 'flash.bin'))
    if (root / 'flash.bin').read_bytes() != images['EC 3']:
        raise RuntimeError('Frozen programming BIN mismatch')
    base = root / 'base.bin'
    base.write_bytes(tagged_microchip_image(images['EC 2'], offset=0x1700))
    component = next(n for n in tree['nodes'] if n['name'] == 'EC 2')
    worker('rebuild_bin', node=component['id'], base=str(base), destination=str(root / 'rebuilt.bin'))
    if (root / 'rebuilt.bin').read_bytes() != base.read_bytes():
        raise RuntimeError('Frozen Microchip reconstruction changed unmapped bytes')


def _check_rebuilds(root, worker):
    from tests.bios_fixtures import (ccg_flash, ccg_update_payload, ite_image, microchip_v3_image,
                                    tagged_microchip_image, v1_image)
    source = root / "fixture.bin"
    base = root / "base.bin"
    v3 = microchip_v3_image(encrypted=True)
    v1 = v1_image(True)
    mirror = ite_image(127 * 1024, mirror_kib=127)
    for component_data, base_data, role in (
            (v3, tagged_microchip_image(v3, size=512 * 1024), 'EC'),
            (v1, tagged_microchip_image(v1, size=256 * 1024), 'EC'),
            (mirror, mirror + bytes(range(256)) * 4, 'EC'),
            (ccg_update_payload(), ccg_flash(), 'USB-PD')):
        source.write_bytes(component_data)
        base.write_bytes(base_data)
        worker('analyze', source=str(source))
        current = json.loads((root / 'tree.json').read_text(encoding='utf-8'))
        component = next(current['nodes'][i] for i in current['regions'] if current['nodes'][i]['name'] == role)
        worker('rebuild_bin', node=component['id'], base=str(base), destination=str(root / 'rebuilt.bin'))
        if (root / 'rebuilt.bin').read_bytes() != base_data:
            raise RuntimeError(f'Frozen {role} reconstruction changed unmapped bytes')


def _check_ec_containers(root, worker):
    from tests.bios_fixtures import (compal_image, ene_banked_image, ite_image, named_pfs,
                                    nds32_image, tagged_microchip_image)
    from tests.bios_container_fixtures import (ami_layout_image, ami_package, dell_envelope,
                                               hp_pss_image)
    source = root / "fixture.bin"
    output = root / "export.zip"
    ec = nds32_image(96 * 1024)
    crc_ec = ite_image(96 * 1024, mirror_kib=96)
    for label, blob, expected in (
            ('AMI ROM layout', ami_layout_image(ec), ec),
            ('AMI reserved area', ami_layout_image(crc_ec + b'\xff' * (64 * 1024)), crc_ec),
            ('ENE banked flash', ami_layout_image(ene_banked_image()), ene_banked_image()),
            ('ENE Compal directory', compal_image(ene_banked_image()), ene_banked_image()),
            ('AMI mixed address map', ami_layout_image(nds32_image(), mixed=True), nds32_image()),
            ('AMI NDS32 partial CRC', ami_package([('EC', '/EC', [nds32_image(256 * 1024, crc_kib=180)])]), nds32_image(256 * 1024, crc_kib=180)),
            ('ENE in larger AMI reservation', ami_layout_image(ene_banked_image() + b'\xff' * (352 * 1024)), ene_banked_image()),
            ('Microchip tagged flash', tagged_microchip_image(), tagged_microchip_image()),
            ('AMI BIOS Guard', ami_package([('arbitrary', '/EC', [ec])]), ec),
            ('Dell compressed PFS', dell_envelope(named_pfs([('Embedded Controller', ec)], 2)), ec),
            ('HP RSA-PSS', hp_pss_image(), hp_pss_image())):
        source.write_bytes(blob)
        worker('analyze', source=str(source))
        tree = json.loads((root / 'tree.json').read_text(encoding='utf-8'))
        ec_nodes = [tree['nodes'][i] for i in tree['regions'] if tree['nodes'][i]['name'] == 'EC']
        if len(ec_nodes) != 1:
            raise RuntimeError(f'Frozen {label} did not identify one EC')
        worker('bin', node=ec_nodes[0]['id'], destination=str(root / 'ec.bin'))
        if (root / 'ec.bin').read_bytes() != expected:
            raise RuntimeError(f'Frozen {label} BIN mismatch')
        if label.startswith(('ENE', 'Microchip')) or label in ('AMI NDS32 partial CRC', 'AMI mixed address map'):
            worker('program_bin', node=ec_nodes[0]['id'], destination=str(root / 'flash.bin'))
            if (root / 'flash.bin').read_bytes() != expected:
                raise RuntimeError(f'Frozen {label} flash BIN mismatch')
        worker('zip', node=0, destination=str(output))
        with zipfile.ZipFile(output) as archive:
            if archive.read('EC/EC.bin') != expected:
                raise RuntimeError(f'Frozen {label} ZIP mismatch')
        if source.read_bytes() != blob:
            raise RuntimeError('Frozen worker changed an input')


def _check_pd_targets(root, worker):
    from tests.bios_container_fixtures import dell_envelope
    from tests.bios_fixtures import ccg_update_payload, named_pfs
    source = root / "fixture.bin"
    output = root / "export.zip"
    pd = ccg_update_payload()
    source.write_bytes(dell_envelope(named_pfs([('Other', b'Q' * 32768),
                                                ('Port Controller 0', pd), ('Port Controller 1', pd)])))
    worker('analyze', source=str(source))
    tree = json.loads((root / 'tree.json').read_text(encoding='utf-8'))
    nodes = [tree['nodes'][i] for i in tree['regions'] if tree['nodes'][i]['name'].startswith('USB-PD')]
    if len(nodes) != 2 or 'identical payload' not in nodes[1]['display_name']:
        raise RuntimeError('Frozen PFS target/duplicate labels missing')
    for i, node in enumerate(nodes):
        if f'Port Controller {i}' not in node['display_name']:
            raise RuntimeError('Frozen PFS target name missing')
        worker('bin', node=node['id'], destination=str(root / 'pd.bin'))
        if (root / 'pd.bin').read_bytes() != pd:
            raise RuntimeError('Frozen CCG payload crossed a package boundary')
    worker('zip', node=0, destination=str(output))
    with zipfile.ZipFile(output) as archive:
        for name in ('USB-PD 1', 'USB-PD 2'):
            if archive.read(f'{name}/{name}.bin') != pd:
                raise RuntimeError('Frozen partial CCG ZIP mismatch')


def check(executable):
    with tempfile.TemporaryDirectory(prefix="spark-bios-build-") as temporary:
        root = Path(temporary)
        request = root / "request.json"

        def worker(action, **kwargs):
            request.write_text(json.dumps({"action": action, "directory": str(root), **kwargs}), encoding="utf-8")
            (root / "result.json").unlink(missing_ok=True)
            subprocess.run([str(executable), "--bios-worker", str(request)], check=True, timeout=60)
            result = json.loads((root / "result.json").read_text(encoding="utf-8"))
            if not result["ok"]:
                raise RuntimeError(result["error"])

        _check_compressed_image(root, worker)
        _check_rebuilds(root, worker)
        _check_ec_containers(root, worker)
        _check_pd_targets(root, worker)
    print("Frozen BIOS worker: BIOS, ITE 8051/NDS32, PHCM v0, Insyde HFDM, HP signed EC, USB-PD, native decompression "
          "AMI ROM maps/BIOS Guard, compressed Dell PFS, HP PSS, ENE banked flash, Microchip tagged flash/reconstruction "
          "and exact BIN/ZIP passed.", flush=True)


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
