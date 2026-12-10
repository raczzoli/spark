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
    firmware_hashes = None
    previous = None
    if args.app_only:
        previous = json.loads((output / "build-info.json").read_text(encoding="utf-8"))
        firmware_hashes = {p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                           for p in (output / "pico-firmwares").rglob("*") if p.is_file()}
        if not firmware_hashes:
            parser.error("--app-only requires the existing Pico firmware distribution")
    run([sys.executable, "-m", "unittest", "discover", "-s", "tests"])
    identity = source_identity()
    identity["firmware_build_id"] = (previous.get("firmware_build_id", previous["build_id"])
                                     if previous else identity["build_id"])
    output.mkdir(parents=True, exist_ok=True)
    print(f"Release: {output}", flush=True)
    boards = [] if args.app_only else list(BOARDS) if args.board == "all" else [args.board]
    for board in boards:
        print(f"Building {board}", flush=True)
        build_firmware(board, args.sdk.resolve(), identity, output / "pico-firmwares", args.toolchain, args.picotool)
    firmware_licenses = output / "pico-firmwares/licenses"
    if not args.app_only:
        firmware_licenses.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "LICENSE", output / "pico-firmwares/LICENSE.txt")
        shutil.copy2(ROOT / "docs/THIRD_PARTY.md", output / "pico-firmwares/THIRD_PARTY.txt")
    shutil.copy2(ROOT / "docs/BATTERIES.md", output / "Battery-Guide.md")
    if not args.app_only:
        shutil.copy2(ROOT / "docs/licenses/Chromium-OS-EC-BSD.txt", firmware_licenses)
        shutil.copy2(ROOT / "docs/licenses/Glasgow-0BSD.txt", firmware_licenses)
        shutil.copy2(args.sdk / "LICENSE.TXT", firmware_licenses / "Raspberry-Pi-Pico-SDK.txt")
        shutil.copy2(args.sdk / "lib/tinyusb/LICENSE", firmware_licenses / "TinyUSB-MIT.txt")
    if not args.firmware_only:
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
    if source_identity()["build_id"] != identity["build_id"]:
        raise RuntimeError("Source changed during the build; rebuild the release")
    if firmware_hashes is not None:
        retained = {p.relative_to(output).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in (output / "pico-firmwares").rglob("*") if p.is_file()}
        if retained != firmware_hashes:
            raise RuntimeError("Existing firmware files changed during an app-only build")
    identity["boards"] = [board for board, filename in BOARDS.items()
                          if (output / "pico-firmwares" / filename).exists()]
    identity["python"] = sys.version.split()[0]
    identity["packages"] = {name: importlib.metadata.version(name)
                            for name in ("PySide6", "pyserial", "pyinstaller", "uefi_firmware")}
    (output / "build-info.json").write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8", newline="\n")
    (output / "README.txt").write_text(
        f"Spark - EC Programmer + PD Controller + BIOS Utils + Battery Analyzer {identity['version']} / {identity['build_id']}\n\n"
        "Automated tests passed. See docs/ENE.md for protocol details.\n"
        "Run app/Spark.exe; pico-firmwares/ contains board-specific UF2 files.\n"
        "Spark checks for a newer stable GitHub Release at each launch. Download ZIP opens the package in your browser; Later dismisses the notice until the next launch.\n"
        "Close Spark when ready, extract the new ZIP and run its Spark.exe. The app and Pico firmware are not replaced automatically.\n"
        "BIOS Utils > BIOS Extractor: open/drop a local image to list identified major regions (BIOS, EC, USB-PD, ME and others). No Pico required.\n"
        "Each row has a visible Download BIN button in the last column. Component BIN saves incomplete EC/PD components separately; it is not a whole-chip image.\n"
        "EC/PD Flash BIN exports recognized zero-based flash images; match the destination controller, board and capacity. No size padding is performed.\n"
        "No chip BIN explains missing flash layout/data; Export component separately saves the original block for format-aware tools.\n"
        "Export all ZIP includes available EC/PD flash images and other regions; unsupported EC/PD components are omitted and listed in EXPORT.txt/tree.json.\n"
        "HP signed components, standalone PHCM blocks and partial CCG updates are not complete chip dumps. No physical programming tests were performed for these extraction checks.\n"
        "ENE banked/Compal-directory images and complete Microchip PHCM v0/v1/v3 images with validated boot tags can be exported as flash BINs. PHCM v1 reconstruction supports digest-only records; external signing keys are not inferred.\n"
        "ITE CRC extents can be shorter than the image; complete EC package/map bounds are revalidated before retaining the remaining flash bytes. AMI maps support mixed absolute/relative addresses and bounded NDS32 CRC images.\n"
        "Build with chip dump reconstructs supported PHCM v0/v1/v3, ITE CRC mirrors or CCG components using matching records in a complete dump from the same board. Boot data, other banks and all bytes outside the mapped records are preserved; no missing data is invented.\n"
        "OEM UEFI update capsules retain their package label and headers; they are not offered as complete SPI chip images.\n"
        "Package targets and versions remain visible; identical payloads are marked while their separate targets/locations are retained. CCG update payloads keep their declared package bounds.\n"
        "Identification uses Intel/Insyde/AMI/Compal maps, AMI BIOS Guard, compressed Dell PFS, PHCM v0/v1/v3, HP RSA/PSS, bounded ITE/ENE images and CCG CY/IF PD metadata. Not identified does not mean absent.\n"
        "BIOS images: up to 128 MiB. Encrypted/proprietary contents require a supported parser; EC/PD payloads are not inferred from arbitrary bytes.\n"
        "Install only the UF2 matching your board. Pico 2 H uses Pico-2-RP2350.uf2.\n"
        "Default ITE pins: GP3 SDA, GP2 SCL, common GND. Default timing is unchanged.\n"
        "PD Controller: TI 4CC host interface; read, erase, write and complete verification of external SPI flash.\n"
        "CCG HPI: read, erase, write and verification of firmware regions; bootloader preserved, CY/IF metadata checked.\n"
        "CCG Write accepts a region dump or full-flash binary; power-cycle afterwards to start the firmware.\n"
        "CCG requires a separate HPI bootloader; hybrid secondary-base layouts and SWD/SROM replacement are not included.\n"
        "STUSB4500/4700/4710: read, erase, write and complete verification of 40-byte configuration NVM, not executable firmware.\n"
        "Default PD pins: GP3 SDA, GP2 SCL, common GND; target powered separately.\n"
        "Select the PD model; its host address is discovered automatically.\n"
        "External SPI: locate the flash chip, determine its capacity and select Size manually; no size is preselected.\n"
        "Size stays visible beside SDA/SCL; internal-memory profiles show their capacity with editing disabled.\n"
        "Battery tab: offline connector search, SBS readings, monitoring, PDF/JSON/CSV reports.\n"
        "Default battery pins: GP7 DATA, GP9 CLOCK, common GND; battery B+ stays off Pico.\n"
        "Physical pin numbers are shown only for the standard 40-pin Pico footprint.\n"
        "TI bq40z50-R3 access profile needs the battery's own keys.\n"
        "ID 4555 / firmware 0003 supports read-only diagnostics; no service commands.\n"
        "EC Read uses one pass over the selected range; MEC1663 checks repeated word samples for read glitches.\n"
        "Write erases, programs and verifies; no automatic backup.\n"
        "ITE IT51xx/IT55xx/IT8xxx: Read, Write, Erase; Write verifies the complete image.\n"
        "Size: numeric/manual for ITE (64/128/192/256/384/512/1024 KiB); automatic and locked for ENE.\n"
        "ENE: GP2 CLK, GP3 DI, GP4 DO, GP5 CS, common GND; confirm target strap/pins.\n"
        "ENE models: KB9012QF, KB9022Q, KB9028Q, KB902FQ C, KB9052QD, KB9052QE (128 KiB).\n"
        "KB9548QF2 A0/07: 160 KiB, model-specific EDI wiring.\n"
        "Microchip MEC1503: automatic detection, Read, Write, Erase and verification of one or two PHCM v1 EC images, independent of laptop model.\n"
        "MEC1503 Size comes from boot metadata. Write accepts a Read backup, a PHCM v1 image, a supported Lenovo EC capsule or a valid tagged flash dump, matching the detected image geometry.\n"
        "MEC1503 Erase retains boot headers and clears firmware/trailers. Boundary sectors are restored and verified to preserve other flash contents. Uses configured SAF or direct SPI.\n"
        "Only ROM-declared EC images are included; unknown layouts or auxiliary data outside those images are not inferred. No whole-BIOS mode.\n"
        "MEC1527 and MEC1727: Read, Write, Erase and verification of complete integrated SST25PF040C flash. Active SAF is rejected for these profiles.\n"
        "MEC1527/MEC1727 Size is fixed at 512 KiB. No manual layout, CS or offset selection.\n"
        "MEC1663: fixed 256 KiB internal flash, Read/Write/Erase and complete verification through ARC/JTAG. EEPROM preserved.\n"
        "MEC1663 defaults: GP3 TMS, GP2 TCK, GP4 TDI, GP5 TDO; optional nTRST. Select GPIOs in the application.\n"
        "SWD MEC models use existing board flash routing; SWD must be enabled and other flash users stopped. No unlocking or automatic unprotection.\n"
        "SWD MEC defaults: GP3 SWDIO, GP2 SWCLK, common GND; target powered by its board. No OpenOCD/MPLAB installation.\n"
        "Other MEC models are excluded from the application catalog pending complete storage/access profiles. See README.\n"
        "Nuvoton NPCX: SWD read, sector erase, page program and full verification in the same Pico firmware.\n"
        "Select the model; flash capacity is detected from JEDEC ID. No OpenOCD installation required.\n"
        "NPCX defaults: GP3 SWDIO, GP2 SWCLK, common GND; target powered by its board.\n"
        "NPCX protected flash remains readable; automatic unprotection and locked-debug recovery are not provided.\n"
        "NPCX model IDs, flash capacities and operation limits are documented in the repository README.\n"
        "Source and instructions: https://github.com/raczzoli/spark\n",
        encoding="utf-8", newline="\n")
    entries = []
    release_files = [output / "README.txt", output / "build-info.json", output / "Battery-Guide.md"]
    for folder in ("app", "pico-firmwares"):
        release_files.extend((output / folder).rglob("*"))
    for path in sorted(release_files):
        if path.is_file():
            entries.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(output).as_posix()}")
    (output / "SHA256SUMS.txt").write_text("\n".join(entries) + "\n", encoding="utf-8", newline="\n")
    print(f"Release ready: {output}", flush=True)


if __name__ == "__main__":
    main()
