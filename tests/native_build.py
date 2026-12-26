# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile firmware against recording buses in per-test temporary directories."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SWD_SOURCES = (
    "firmware/mec.c", "firmware/mec_commands.c",
    "firmware/npcx.c", "firmware/npcx_commands.c",
    "firmware/ec_commands.c", "firmware/device_runtime.c",
    "firmware/usb_commands.c", "firmware/usb_output.c", "tests/native/mec1663_stub.c",
)


def build_native(test_class, harness, *sources, stubs=True):
    if importlib.util.find_spec("ziglang"):
        compiler = [sys.executable, "-m", "ziglang", "cc"]
    else:
        cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("gcc")
        if not cc:
            raise RuntimeError("Native tests need a C compiler or ziglang")
        compiler = [cc]

    temp = tempfile.TemporaryDirectory()
    test_class.addClassCleanup(temp.cleanup)
    exe = Path(temp.name) / (Path(harness).stem + (".exe" if os.name == "nt" else ""))
    includes = ["-Itests/native", "-Ifirmware"] if stubs else ["-Ifirmware"]
    result = subprocess.run([*compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
                             *includes, harness, *sources, "-o", str(exe)],
                            cwd=ROOT, capture_output=True, text=True, timeout=180)
    if result.returncode:
        raise RuntimeError(f"Failed to compile {harness}\n{result.stdout}{result.stderr}")
    return exe
