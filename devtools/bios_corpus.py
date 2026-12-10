# SPDX-License-Identifier: GPL-2.0-or-later
"""Repeatable offline corpus analysis through Spark's isolated BIOS worker.

Samples and downloaded OEM archives stay outside the source tree. The manifest
records provenance and exact hashes; this runner never installs firmware.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import subprocess
import struct
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('corpus', type=Path)
    parser.add_argument('--tag', required=True)
    parser.add_argument('--executable', type=Path)
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--sample', action='append')
    parser.add_argument('--split', choices=('development', 'holdout'))
    parser.add_argument('--verify-exports', action='store_true')
    parser.add_argument('--verify-programming', action='store_true')
    parser.add_argument('--compare-tag', help='Require identical regions/hashes to another analysis tag')
    args = parser.parse_args()
    corpus = args.corpus.resolve()
    samples = [json.loads(p.read_text(encoding='utf-8')) for p in
               sorted((corpus / 'samples').glob('*/sample.json'))]
    if args.sample:
        samples = [s for s in samples if s['id'] in args.sample]
    if args.split:
        samples = [s for s in samples if s['split'] == args.split]
    output = corpus / args.tag
    output.mkdir(exist_ok=True)
    engine = ([str(args.executable.resolve()), '--bios-worker'] if args.executable else
              [sys.executable, '-m', 'app.bios_worker'])
    fingerprint = hashlib.sha256()
    engine_files = ([args.executable.resolve()] if args.executable else
                    sorted((ROOT / 'app').glob('*.py')) + [ROOT / 'app/requirements.txt'])
    for path in engine_files:
        fingerprint.update(path.name.encode() + b'\0' + path.read_bytes() + b'\0')
    engine_hash = fingerprint.hexdigest()

    def analyze(sample):
        directory = output / sample['id']
        directory.mkdir(exist_ok=True)
        source = corpus / sample['input_path']
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        assert digest == sample['input_sha256'], (sample['id'], 'Input hash changed')
        report_path = directory / 'report.json'
        if report_path.exists():
            report = json.loads(report_path.read_text(encoding='utf-8'))
            assert report['input_sha256'] == digest
            assert report.get('engine_sha256') == engine_hash, 'Use a new --tag when the engine changes'
            assert not args.verify_exports or report.get('exports_verified'), 'Use a new --tag for export validation'
            assert not args.verify_programming or report.get('programming_verified'), 'Use a new --tag for programming validation'
            return report
        request = directory / 'request.json'
        request.write_text(json.dumps({'action': 'analyze', 'source': str(source),
                                       'directory': str(directory)}), encoding='utf-8')
        started = time.monotonic()
        report = {k: sample[k] for k in ('id', 'vendor', 'model', 'model_year', 'split', 'input_sha256')}
        report['engine_sha256'] = engine_hash

        def worker(action, expect_error=False, **kwargs):
            request.write_text(json.dumps({'action': action, 'directory': str(directory), **kwargs}), encoding='utf-8')
            (directory / 'result.json').unlink(missing_ok=True)
            completed = subprocess.run([*engine, str(request)], cwd=ROOT, timeout=190 if action.endswith('zip') else 130,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            result = json.loads((directory / 'result.json').read_text(encoding='utf-8'))
            if expect_error:
                assert completed.returncode and not result['ok'], 'Component was incorrectly offered as a chip BIN'
                return
            completed.check_returncode()
            if not result['ok']:
                raise ValueError(result.get('error'))
        try:
            worker('analyze', source=str(source))
            tree = json.loads((directory / 'tree.json').read_text(encoding='utf-8'))
            regions = []
            with (directory / 'data.bin').open('rb') as cache:
                pfs_bounds = []
                for container in tree['nodes']:
                    if container['name'] != 'Dell PFS' or container['kind'] != 'Decoded buffer':
                        continue
                    extent = container['span']
                    cache.seek(extent['offset'])
                    pfs = cache.read(extent['size'])
                    assert pfs[:8] == b'PFS.HDR.' and pfs[-8:] == b'PFS.FTR.'
                    cursor, limits = 16, []
                    while cursor < len(pfs) - 16:
                        revision = struct.unpack_from('<I', pfs, cursor + 16)[0]
                        header_size = {1: 72, 2: 88}[revision]
                        sizes = struct.unpack_from('<4I', pfs, cursor + 40)
                        start = extent['offset'] + cursor + header_size
                        limits.append((start, start + sizes[0]))
                        cursor += header_size + sum(sizes)
                    assert cursor == len(pfs) - 16
                    pfs_bounds.append((extent, limits))
                for index in tree['regions']:
                    node = tree['nodes'][index]
                    span = node['span']
                    cache.seek(span['offset'])
                    payload = cache.read(span['size'])
                    assert len(payload) == span['size']
                    if node['name'].startswith('USB-PD'):
                        for container, limits in pfs_bounds:
                            if container['offset'] <= span['offset'] < container['offset'] + container['size']:
                                assert any(a <= span['offset'] and span['offset'] + span['size'] <= b
                                           for a, b in limits), 'PD export crosses a declared PFS payload boundary'
                    if span['source_offset'] is not None:
                        with source.open('rb') as original:
                            original.seek(span['source_offset'])
                            assert original.read(span['size']) == payload
                    regions.append({'name': node['name'], 'display_name': node.get('display_name', node['name']),
                                    'format': node['kind'], 'span': span,
                                    'sha256': hashlib.sha256(payload).hexdigest(),
                                    'evidence': node.get('note', ''),
                                    'programming': node.get('programming', False),
                                    'programming_note': node.get('programming_note', '')})
            if args.verify_exports:
                for index, region in zip(tree['regions'], regions):
                    destination = directory / f'region-{index}.bin'
                    worker('bin', node=index, destination=str(destination))
                    assert hashlib.sha256(destination.read_bytes()).hexdigest() == region['sha256']
                archive_path = directory / 'regions.zip'
                worker('zip', node=0, destination=str(archive_path))
                with zipfile.ZipFile(archive_path) as archive:
                    assert archive.testzip() is None
                    manifest = json.loads(archive.read('tree.json'))
                    assert len(manifest['nodes']) == len(regions)
                    for record, region in zip(manifest['nodes'], regions):
                        assert record['name'] == region['name']
                        assert record.get('display_name', record['name']) == region['display_name']
                        blob = archive.read(record['files']['node']['path'])
                        assert len(blob) == region['span']['size']
                        assert hashlib.sha256(blob).hexdigest() == region['sha256']
                report['exports_verified'] = True
            if args.verify_programming:
                for index, region in zip(tree['regions'], regions):
                    if not region['programming_note']:
                        continue
                    destination = directory / f'flash-{index}.bin'
                    worker('program_bin', node=index, destination=str(destination),
                           expect_error=not region['programming'])
                    if region['programming']:
                        assert hashlib.sha256(destination.read_bytes()).hexdigest() == region['sha256']
                    else:
                        assert not destination.exists(), 'Blocked component created a chip BIN'
                archive_path = directory / 'programming.zip'
                worker('program_zip', node=0, destination=str(archive_path))
                with zipfile.ZipFile(archive_path) as archive:
                    assert archive.testzip() is None
                    assert 'EXPORT.txt' in archive.namelist()
                    manifest = json.loads(archive.read('tree.json'))
                    assert manifest['export_mode'] == 'programming'
                    assert len(manifest['nodes']) == len(regions)
                    for record, region in zip(manifest['nodes'], regions):
                        if region['programming_note'] and not region['programming']:
                            assert not record['files'], 'Component leaked into programming ZIP'
                        else:
                            blob = archive.read(record['files']['node']['path'])
                            assert hashlib.sha256(blob).hexdigest() == region['sha256']
                report['programming_verified'] = True
            if args.compare_tag:
                previous = json.loads((corpus / args.compare_tag / sample['id'] / 'report.json').read_text())
                def signature(rows):
                    return [(r['name'], r.get('display_name', r['name']), r['format'], r['span']['size'], r['sha256'],
                             r.get('programming', False), r.get('programming_note', '')) for r in rows]
                assert previous['ok'] and previous['input_sha256'] == digest
                assert signature(previous['regions']) == signature(regions), 'Source/frozen region mismatch'
                report['matches_tag'] = args.compare_tag
            report.update(ok=True, format=tree['format'], node_count=len(tree['nodes']),
                          warnings=tree['warnings'], regions=regions)
        except Exception as error:
            report.update(ok=False, error=str(error))
        report['seconds'] = round(time.monotonic() - started, 2)
        assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
        report_path.write_text(json.dumps(report, indent=2), encoding='utf-8')
        return report

    reports = []
    with ThreadPoolExecutor(max_workers=max(1, min(args.jobs, 4))) as pool:
        for future in as_completed([pool.submit(analyze, sample) for sample in samples]):
            result = future.result()
            reports.append(result)
            summary = [(r['name'], r['format'], r['span']['size']) for r in result.get('regions', [])]
            print(result['id'], result['seconds'], summary or result.get('error'), flush=True)
    (output / 'results.json').write_text(json.dumps(sorted(reports, key=lambda x: x['id']), indent=2),
                                       encoding='utf-8')
    return 0 if all(r.get('ok') for r in reports) else 1


if __name__ == '__main__':
    raise SystemExit(main())
