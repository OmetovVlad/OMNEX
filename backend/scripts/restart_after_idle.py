"""Restart only this WebApp backend after all active responses finish."""
import json
import subprocess
import sys
import time
from pathlib import Path

try:
    from . import api_client as api
except ImportError:
    import api_client as api

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "restart.log"

def log(message):
    with LOG.open("a", encoding="utf-8-sig") as stream:
        stream.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")

def running():
    result = api.call("GET", "/api/sessions", tok=api.token())
    if not isinstance(result, list):
        raise RuntimeError("Cannot verify active sessions")
    return any(s.get("running") or s.get("background") for s in result)


def backend_process():
    """Validate the exact loopback listener without requiring WMI permissions."""
    import ctypes
    from ctypes import wintypes as w
    table = subprocess.check_output(["netstat", "-ano", "-p", "tcp"], stdin=subprocess.DEVNULL,
                                    creationflags=0x08000000).decode("ascii", "replace")
    matches = [line.split() for line in table.splitlines()]
    pids = {int(row[4]) for row in matches if len(row) == 5 and row[0] == "TCP"
            and row[1] == "127.0.0.1:8787" and row[2] == "0.0.0.0:0"}
    if len(pids) != 1:
        raise RuntimeError("Cannot identify the WebApp listener")
    pid = pids.pop()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        class UnicodeString(ctypes.Structure):
            _fields_ = [("length", w.USHORT), ("maximum_length", w.USHORT), ("buffer", ctypes.c_void_p)]
        query = ctypes.WinDLL("ntdll").NtQueryInformationProcess
        query.argtypes = [w.HANDLE, w.ULONG, ctypes.c_void_p, w.ULONG, ctypes.POINTER(w.ULONG)]
        query.restype = w.LONG
        buffer = ctypes.create_string_buffer(131072)
        length = w.ULONG()
        result = query(handle, 60, buffer, len(buffer), ctypes.byref(length))
        if result < 0:
            raise RuntimeError("Cannot verify the listener command line")
        value = UnicodeString.from_buffer(buffer)
        command = ctypes.wstring_at(value.buffer, value.length // 2)
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        shell.CommandLineToArgvW.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
        shell.CommandLineToArgvW.restype = ctypes.POINTER(w.LPWSTR)
        count = ctypes.c_int()
        argv = shell.CommandLineToArgvW(command, ctypes.byref(count))
        if not argv:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            args = [argv[i] for i in range(count.value)]
        finally:
            kernel.LocalFree.argtypes = [ctypes.c_void_p]
            kernel.LocalFree(argv)
        expected = ROOT / ".venv" / "Scripts" / "python.exe"
        if len(args) != 3 or Path(args[0]).resolve() != expected.resolve() or args[1:] != ["-m", "app"]:
            raise RuntimeError("Unexpected WebApp port owner; restart refused")
        return pid
    finally:
        kernel.CloseHandle(handle)

def terminate(pid):
    """Stop the verified listener directly; a console-less pythonw cannot rely on a PowerShell child."""
    import ctypes
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel.TerminateProcess(handle, 1):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)


def main():
    if "--check" in sys.argv:
        print("busy" if running() else "idle")
        return
    if "--check-process" in sys.argv:
        print(json.dumps({"pid": backend_process(), "verified": True}))
        return
    idle_since = None
    deadline = time.monotonic() + 1800
    while time.monotonic() < deadline:
        try:
            busy = running()
        except Exception:
            busy = True
        if busy:
            idle_since = None
        elif idle_since is None:
            idle_since = time.monotonic()
        elif time.monotonic() - idle_since >= 5:
            break
        time.sleep(2)
    else:
        log("Restart cancelled: backend remained busy or unavailable")
        return
    # Flush the shared profile before the old backend is stopped. In particular,
    # newly created sign-in cookies must survive a browser-runtime update.
    try:
        if running():
            log("Restart cancelled: a new response started")
            return
        result = api.call("POST", "/api/browser/stop", {}, tok=api.token())
        if not result.get("ok"):
            raise RuntimeError("browser stop was not confirmed")
    except Exception:
        log("Restart cancelled: could not save and close the shared browser")
        return
    try:
        pid = backend_process()
        terminate(pid)
    except Exception as exc:
        log(f"Restart cancelled: listener validation or stop failed ({type(exc).__name__}: {exc})")
        return
    # The existing supervisor starts the replacement without touching the tunnel.
    for _ in range(30):
        time.sleep(2)
        try:
            if api.call("GET", "/api/health").get("ok"):
                log("Backend restarted after idle; health check passed")
                return
        except Exception:
            pass
    log("Backend stopped after idle; replacement health check timed out")

if __name__ == "__main__":
    main()
