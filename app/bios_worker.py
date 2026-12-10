# SPDX-License-Identifier: GPL-2.0-or-later
"""Private subprocess entry point for file analysis and streaming exports."""
import json
import os
from pathlib import Path
import sys


def limit_memory():
    """Keep malformed/native decompression failures out of the GUI process."""
    limit = 2 * 1024 ** 3
    if os.name == "nt":
        import ctypes as c
        from ctypes import wintypes as w

        class Basic(c.Structure):
            _fields_ = [("process_time", c.c_longlong), ("job_time", c.c_longlong),
                        ("flags", w.DWORD), ("min_working", c.c_size_t),
                        ("max_working", c.c_size_t), ("active", w.DWORD),
                        ("affinity", c.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]

        class IO(c.Structure):
            _fields_ = [(name, c.c_ulonglong) for name in
                        ("read_ops", "write_ops", "other_ops", "read", "write", "other")]

        class Extended(c.Structure):
            _fields_ = [("basic", Basic), ("io", IO), ("process_memory", c.c_size_t),
                        ("job_memory", c.c_size_t), ("peak_process", c.c_size_t), ("peak_job", c.c_size_t)]

        api = c.WinDLL("kernel32", use_last_error=True)
        api.CreateJobObjectW.argtypes = [c.c_void_p, w.LPCWSTR]
        api.CreateJobObjectW.restype = w.HANDLE
        api.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
        api.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        api.GetCurrentProcess.restype = w.HANDLE
        api.CloseHandle.argtypes = [w.HANDLE]
        handle = api.CreateJobObjectW(None, None)
        info = Extended()
        info.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
        info.process_memory = limit
        if not handle:
            raise OSError("Could not create the analysis memory limit.")
        if not api.SetInformationJobObject(handle, 9, c.byref(info), c.sizeof(info)) or not api.AssignProcessToJobObject(
                handle, api.GetCurrentProcess()):
            api.CloseHandle(handle)
            raise OSError("Could not apply the analysis memory limit.")
        # The process remains in the job until it exits; retain the handle.
        return handle
    else:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


def main(args=None):
    args = sys.argv[1:] if args is None else args
    if len(args) != 1:
        return 2
    request_path = Path(args[0])
    result_path = request_path.with_name("result.json")
    try:
        memory_job = limit_memory()
        request = json.loads(request_path.read_text(encoding="utf-8"))
        directory = Path(request["directory"])
        if request["action"] == "analyze":
            from .bios_parser import analyze
            analyze(Path(request["source"]), directory)
        else:
            from .bios import BiosTree, export_bin, export_zip, export_programming_bin
            tree = BiosTree.load(directory)
            node_id = request["node"]
            if not isinstance(node_id, int) or not 0 <= node_id < len(tree.nodes):
                raise ValueError("Invalid component selection.")
            if request["action"] in ("zip", "program_zip"):
                export_zip(directory, tree, node_id, Path(request["destination"]),
                           programming=request["action"] == "program_zip")
            elif request["action"] == "program_bin":
                export_programming_bin(directory, tree, node_id, Path(request["destination"]))
            elif request["action"] == "rebuild_bin":
                from .bios import export_rebuilt_bin
                export_rebuilt_bin(directory, tree, node_id, Path(request['base']), Path(request['destination']))
            elif request["action"] in ("bin", "body"):
                export_bin(directory, tree, node_id, Path(request["destination"]), request["action"] == "body")
            else:
                raise ValueError("Unknown export action.")
        result = {"ok": True}
    except MemoryError:
        result = {"ok": False, "error": "Analysis exceeded the 2 GiB memory limit. Load a smaller region."}
    except Exception as error:
        result = {"ok": False, "error": str(error)[:1000] or type(error).__name__}
    result_path.write_text(json.dumps(result), encoding="utf-8")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
