# SPDX-License-Identifier: GPL-2.0-or-later
"""Download hash-pinned BIOS research archives; never launch OEM updaters.

Default manifest: docs/bios-corpus-manifest.json. Binaries belong in an ignored
local corpus directory. CAB/ZIP extraction uses standard tools; nested updater
archives require a separately supplied 7-Zip executable.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def acquire(sample, corpus, seven_zip):
    directory = corpus / 'samples' / sample['id']
    directory.mkdir(parents=True, exist_ok=True)
    existing = corpus / sample['input_path']
    if existing.is_file() and sha256(existing) == sample['input_sha256']:
        (directory / 'sample.json').write_text(json.dumps(sample, indent=2), encoding='utf-8')
        return
    name = Path(unquote(urlparse(sample['download_url']).path)).name
    package = directory / name
    if not package.exists() or sha256(package) != sample['package_sha256']:
        request = Request(sample['download_url'], headers={'User-Agent': 'SparkFirmwareResearch/1.0'})
        partial = directory / (name + '.part')
        with urlopen(request, timeout=60) as response, partial.open('wb') as output:
            total = 0
            while chunk := response.read(1024 * 1024):
                total += len(chunk)
                if total > 512 * 1024 * 1024:
                    raise ValueError('Package exceeds 512 MiB')
                output.write(chunk)
        if sha256(partial) != sample['package_sha256']:
            raise ValueError('Package hash differs from the pinned manifest')
        partial.replace(package)
    payload_dir = directory / 'payload'
    payload_dir.mkdir(exist_ok=True)
    if package.suffix.lower() == '.cab':
        filename = sample['payload_filename']
        if filename != Path(filename).name or '/' in filename or '\\' in filename:
            raise ValueError('Invalid CAB member name')
        subprocess.run(['expand.exe', '-F:' + filename, str(package), str(payload_dir)],
                       check=True, capture_output=True, timeout=60)
        payload = payload_dir / filename
    else:
        with zipfile.ZipFile(package) as archive:
            eligible = [i for i in archive.infolist() if 1024 * 1024 <= i.file_size <= 128 * 1024 * 1024 and
                        Path(i.filename).suffix.lower() not in ('.pdf', '.exe', '.dll', '.txt', '.doc', '.docx')]
            if not eligible:
                eligible = [i for i in archive.infolist() if 1024 * 1024 <= i.file_size <= 128 * 1024 * 1024 and
                            Path(i.filename).suffix.lower() == '.exe']
            if not eligible:
                raise ValueError('No BIOS payload candidate in archive')
            member = max(eligible, key=lambda x: x.file_size)
            payload = payload_dir / Path(member.filename).name
            payload.write_bytes(archive.read(member))
        if payload.suffix.lower() == '.exe':
            unpacked = payload_dir / 'unpacked'
            unpacked.mkdir(exist_ok=True)
            subprocess.run([str(seven_zip), 'x', str(payload), '-o' + str(unpacked), '-y'],
                           capture_output=True, check=True, timeout=60)
            candidates = [p for p in unpacked.rglob('*') if p.is_file() and
                          p.suffix.lower() in ('.fd', '.bin', '.rom', '.cap')]
            if not any(sha256(p) == sample['input_sha256'] for p in candidates):
                # Insyde iFdPacker can rotate each byte of its embedded 7z
                # archive. Unpack data only; never execute the SFX updater.
                data = payload.read_bytes()
                marker = data.find(bytes.fromhex('6ef4795f4e'))
                if marker >= 0:
                    data = data[marker:].translate(bytes((x >> 1) | ((x & 1) << 7) for x in range(256)))
                else:
                    marker = data.find(b'7z\xbc\xaf\x27\x1c')
                    data = data[marker:] if marker >= 0 else b''
                if data.startswith(b'7z\xbc\xaf\x27\x1c'):
                    archive = payload_dir / 'ifd-container.7z'
                    archive.write_bytes(data)
                    # Public format password embedded in the OEM SFX stub;
                    # documented by BIOSUtilities' Insyde adapter.
                    password = 'Y`t~i!L@i#t$U%h^s7A*l(f)E-d=y+S_n?i'
                    subprocess.run([str(seven_zip), 'x', str(archive), '-o' + str(unpacked),
                                    '-y', '-p' + password], capture_output=True, check=True, timeout=60)
                    candidates = [p for p in unpacked.rglob('*') if p.is_file() and
                                  p.suffix.lower() in ('.fd', '.bin', '.rom', '.cap')]
            payload = next((p for p in candidates if sha256(p) == sample['input_sha256']), payload)
    if sha256(payload) != sample['input_sha256']:
        raise ValueError('Extracted BIOS hash differs from the pinned manifest')
    metadata = dict(sample, input_path=payload.relative_to(corpus).as_posix(),
                    package_path=package.relative_to(corpus).as_posix())
    (directory / 'sample.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('corpus', type=Path)
    parser.add_argument('--manifest', type=Path, default=ROOT / 'docs/bios-corpus-manifest.json')
    parser.add_argument('--seven-zip', type=Path, default=ROOT / 'vendor/7zip/bin/7z.exe')
    parser.add_argument('--sample', action='append')
    args = parser.parse_args()
    samples = json.loads(args.manifest.read_text(encoding='utf-8'))['samples']
    failures = []
    for sample in samples:
        if args.sample and sample['id'] not in args.sample:
            continue
        try:
            acquire(sample, args.corpus.resolve(), args.seven_zip.resolve())
            print('Verified', sample['id'], flush=True)
        except Exception as error:
            failures.append(sample['id'])
            print('Failed', sample['id'], str(error), flush=True)
    return bool(failures)


if __name__ == '__main__':
    raise SystemExit(main())
