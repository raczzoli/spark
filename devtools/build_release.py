# SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
# SPDX-License-Identifier: GPL-2.0-or-later

"""Build a local distribution. No USB devices are accessed."""
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BOARDS = {
    "pico": "Pico-RP2040.uf2",
    "pico_w": "Pico-W-RP2040.uf2",
    "pico2": "Pico-2-RP2350.uf2",
    "pico2_w": "Pico-2-W-RP2350.uf2",
    "waveshare_rp2040_zero": "Waveshare-RP2040-Zero.uf2",
    "waveshare_rp2350_tiny": "Waveshare-RP2350-Tiny.uf2",
    "waveshare_rp2350_zero": "Waveshare-RP2350-Zero.uf2",
    "waveshare_rp2350_usb_a": "Waveshare-RP2350-USB-A.uf2",
    "seeed_xiao_rp2040": "Seeed-XIAO-RP2040.uf2",
    "seeed_xiao_rp2350": "Seeed-XIAO-RP2350.uf2",
}


def source_identity():
    files = [ROOT / "VERSION", ROOT / "Spark.spec", ROOT / "run_gui.py",
             ROOT / "requirements-release.txt"]
    for folder in ("app", "firmware", "devtools", "tests"):
        files += [p for p in (ROOT / folder).rglob("*") if p.is_file()
                  and not any(part.startswith("build") or part == "__pycache__"
                              for part in p.relative_to(ROOT / folder).parts[:-1])
                  and p.suffix in (".py", ".c", ".h", ".in", ".pio", ".txt", ".png", ".json")]
    digest = hashlib.sha256()
    for path in sorted(files):
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0")
        data = path.read_bytes()
        digest.update(data if path.suffix == ".png" else data.replace(b"\r\n", b"\n"))
        digest.update(b"\0")
    return {"version": (ROOT / "VERSION").read_text().strip(),
            "build_id": digest.hexdigest()[:12], "source_sha256": digest.hexdigest()}


def run(args, **kwargs):
    subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True, **kwargs)


def executable(name):
    local = Path(sys.executable).parent / (name + (".exe" if os.name == "nt" else ""))
    return str(local) if local.exists() else shutil.which(name) or name


def check_uf2(path, board, build_id):
    data = path.read_bytes()
    if not data or len(data) % 512:
        raise ValueError(f"Invalid UF2 size: {path}")
    families, payload = set(), bytearray()
    for offset in range(0, len(data), 512):
        first, second, flags, address, size, index, count, family = struct.unpack_from("<8I", data, offset)
        if (first, second) != (0x0A324655, 0x9E5D5157) or size > 476:
            raise ValueError(f"Invalid UF2 header: {path}")
        if struct.unpack_from("<I", data, offset + 508)[0] != 0x0AB16F30 or not flags & 0x2000:
            raise ValueError(f"Invalid UF2 family/footer: {path}")
        families.add(family)
        payload.extend(data[offset+32:offset+32+size])
    rp2350 = "2350" in board or board.startswith("pico2")
    expected = {0xE48BFF57, 0xE48BFF59} if rp2350 else {0xE48BFF56}
    if families != expected or board.encode() + b"\0" not in payload or build_id.encode() not in payload:
        raise ValueError(f"UF2 board/family/build mismatch: {path}")


def build_firmware(board, sdk, identity, output, toolchain=None, picotool=None):
    build = ROOT / "firmware" / ("build-" + board.replace("_", "-"))
    args = [executable("cmake"), "-S", "firmware", "-B", build, "-G", "Ninja",
            f"-DPICO_SDK_PATH={sdk.as_posix()}", f"-DPICO_BOARD={board}",
            f"-DEC_BUILD_ID={identity['build_id']}", "-DCMAKE_BUILD_TYPE=Release",
            f"-DCMAKE_MAKE_PROGRAM={executable('ninja')}"]
    if toolchain:
        args.append(f"-DPICO_TOOLCHAIN_PATH={Path(toolchain).resolve().as_posix()}")
    if picotool:
        args.append(f"-Dpicotool_DIR={Path(picotool).resolve().as_posix()}")
    run(args)
    run([executable("cmake"), "--build", build, "--parallel", "4"])
    source = build / "pico_ec_probe.uf2"
    check_uf2(source, board, identity["build_id"])
    output.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, output / BOARDS[board])


def firmware_hashes(output):
    return {path.relative_to(output).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (output / "pico-firmwares").rglob("*") if path.is_file()}


def copy_firmware_licenses(sdk, output):
    firmware_licenses = output / "licenses"
    firmware_licenses.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "LICENSE", output / "LICENSE.txt")
    shutil.copy2(ROOT / "docs/THIRD_PARTY.md", output / "THIRD_PARTY.txt")
    shutil.copy2(ROOT / "docs/licenses/Chromium-OS-EC-BSD.txt", firmware_licenses)
    shutil.copy2(ROOT / "docs/licenses/Glasgow-0BSD.txt", firmware_licenses)
    shutil.copy2(sdk / "LICENSE.TXT", firmware_licenses / "Raspberry-Pi-Pico-SDK.txt")
    shutil.copy2(sdk / "lib/tinyusb/LICENSE", firmware_licenses / "TinyUSB-MIT.txt")


def build_app(output, identity):
    metadata = ROOT / "build/package_metadata/build-info.json"
    metadata.parent.mkdir(parents=True, exist_ok=True)
    metadata.write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8", newline="\n")
    env = dict(os.environ, EC_BUILD_INFO_FILE=str(metadata))
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", output / "app",
         "Spark.spec"], env=env)
    run([output / "app/Spark.exe", "--smoke-test"],
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), timeout=60)
    run([sys.executable, ROOT / "devtools/check_bios_build.py", output / "app/Spark.exe"])
    legacy_exe = output / "app/EC-Programmer.exe"
    if legacy_exe.exists():
        legacy_exe.unlink()
    shutil.copy2(ROOT / "LICENSE", output / "app/LICENSE.txt")
    shutil.copy2(ROOT / "docs/THIRD_PARTY.md", output / "app/THIRD_PARTY.txt")
    shutil.copytree(ROOT / "docs/licenses", output / "app/licenses", dirs_exist_ok=True)


def write_manifests(output, identity):
    identity["boards"] = [board for board, filename in BOARDS.items()
                          if (output / "pico-firmwares" / filename).exists()]
    identity["python"] = sys.version.split()[0]
    identity["packages"] = {name: importlib.metadata.version(name)
                            for name in ("PySide6", "pyserial", "pyinstaller", "uefi_firmware")}
    (output / "build-info.json").write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8", newline="\n")
    template = (ROOT / "devtools/release_readme.txt").read_text(encoding="utf-8")
    (output / "README.txt").write_text(template.format(**identity), encoding="utf-8", newline="\n")
    entries = []
    release_files = [output / "README.txt", output / "build-info.json"]
    for folder in ("app", "pico-firmwares"):
        release_files.extend((output / folder).rglob("*"))
    for path in sorted(release_files):
        if path.is_file():
            entries.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(output).as_posix()}")
    (output / "SHA256SUMS.txt").write_text("\n".join(entries) + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", choices=["all", *BOARDS], default="all")
    parser.add_argument("--sdk", type=Path, default=os.environ.get("PICO_SDK_PATH", ROOT / "vendor/pico-sdk"))
    parser.add_argument("--toolchain", help="Arm GNU toolchain root, if not on PATH")
    parser.add_argument("--picotool", help="Directory containing picotoolConfig.cmake")
    parser.add_argument("--firmware-only", action="store_true")
    parser.add_argument("--app-only", action="store_true", help="Update the app and retain the existing Pico firmware files")
    parser.add_argument("--output", type=Path, default=ROOT / "release",
                        help="Distribution directory (default: release/, updated in place)")
    args = parser.parse_args()
    if args.app_only and args.firmware_only:
        parser.error("Choose either --app-only or --firmware-only")
    if not args.firmware_only and os.name != "nt":
        parser.error("Build the Windows GUI on Windows, or use --firmware-only")
    if not args.app_only and not (args.sdk / "external/pico_sdk_import.cmake").is_file():
        parser.error("Pico SDK missing; provide --sdk or PICO_SDK_PATH")
    output = args.output.resolve()
    retained = None
    previous = None
    if args.app_only:
        previous = json.loads((output / "build-info.json").read_text(encoding="utf-8"))
        retained = firmware_hashes(output)
        if not retained:
            parser.error("--app-only requires the existing Pico firmware distribution")
    run([sys.executable, "-m", "unittest", "discover", "-s", "tests"])
    identity = source_identity()
    identity["firmware_build_id"] = (previous.get("firmware_build_id", previous["build_id"])
                                     if previous else identity["build_id"])
    output.mkdir(parents=True, exist_ok=True)
    print(f"Release: {output}", flush=True)
    if not args.app_only:
        boards = BOARDS if args.board == "all" else [args.board]
        firmware_dir = output / "pico-firmwares"
        for board in boards:
            print(f"Building {board}", flush=True)
            build_firmware(board, args.sdk.resolve(), identity, firmware_dir, args.toolchain, args.picotool)
        copy_firmware_licenses(args.sdk, firmware_dir)
    if not args.firmware_only:
        build_app(output, identity)
    if source_identity()["build_id"] != identity["build_id"]:
        raise RuntimeError("Source changed during the build; rebuild the release")
    if retained is not None and firmware_hashes(output) != retained:
        raise RuntimeError("Existing firmware files changed during an app-only build")
    write_manifests(output, identity)
    print(f"Release ready: {output}", flush=True)


if __name__ == "__main__":
    main()
