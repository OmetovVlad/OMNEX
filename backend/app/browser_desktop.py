"""Run the shared desktop browser normally, then attach over loopback CDP."""
from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path

OFFSCREEN = -32000
log = logging.getLogger(__name__)


class _Windows:
    """Hide only top-level windows owned by our Edge process."""

    def __init__(self):
        from ctypes import wintypes as w
        self.w = w
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        self.user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
        self.user32.IsWindowVisible.argtypes = [w.HWND]
        self.user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
        self.callback = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def owner(self, hwnd):
        pid = self.w.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def find(self, pid, prefix):
        found = []

        def visit(hwnd, _):
            title = ctypes.create_unicode_buffer(512)
            self.user32.GetWindowTextW(hwnd, title, 512)
            if title.value.startswith(prefix) and self.owner(hwnd) == pid:
                found.append(hwnd)
            return True

        self.user32.EnumWindows(self.callback(visit), 0)
        return found

    def hide(self, pid, hwnd):
        # A handle of a closed window can be reused by another program: check the owner first.
        if self.owner(hwnd) == pid and self.user32.IsWindowVisible(hwnd):
            self.user32.ShowWindow(hwnd, 0)  # SW_HIDE


class _WindowsJob:
    """Close only our browser tree if the backend exits or is forcibly restarted."""

    def __init__(self, process):
        from ctypes import wintypes as w

        class Limits(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
                        ("flags", w.DWORD), ("min_working_set", ctypes.c_size_t),
                        ("max_working_set", ctypes.c_size_t), ("active_process_limit", w.DWORD),
                        ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("basic", Limits), ("io", ctypes.c_ulonglong * 6),
                        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t)]

        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
        self.api.CreateJobObjectW.restype = w.HANDLE
        self.api.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        self.api.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        self.api.CloseHandle.argtypes = [w.HANDLE]
        self.handle = self.api.CreateJobObjectW(None, None)
        try:
            if not self.handle:
                raise ctypes.WinError(ctypes.get_last_error())
            limits = ExtendedLimits()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not self.api.AssignProcessToJobObject(self.handle, int(process._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


_MAC_APPS = {"msedge": "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
             "chrome": "Google Chrome.app/Contents/MacOS/Google Chrome",
             "chromium": "Chromium.app/Contents/MacOS/Chromium"}
_LINUX_BINARIES = {"msedge": ("microsoft-edge", "microsoft-edge-stable"),
                   "chrome": ("google-chrome", "google-chrome-stable"),
                   "chromium": ("chromium", "chromium-browser")}


def installed_browser(channel: str) -> Path | None:
    """Путь к установленному Edge/Chrome/Chromium на Windows, macOS или Linux."""
    if os.name == "nt":
        suffix = {"msedge": "Microsoft/Edge/Application/msedge.exe",
                  "chrome": "Google/Chrome/Application/chrome.exe"}.get(channel)
        roots = [os.getenv("PROGRAMFILES(X86)", "C:/Program Files (x86)"),
                 os.getenv("PROGRAMFILES", "C:/Program Files"), os.getenv("LOCALAPPDATA", "")]
        candidates = [Path(root) / suffix for root in roots if root and suffix]
    elif sys.platform == "darwin":
        app = _MAC_APPS.get(channel)
        candidates = [base / app for base in (Path("/Applications"), Path.home() / "Applications") if app]
    else:
        candidates = [Path(found) for name in _LINUX_BINARIES.get(channel, ()) if (found := shutil.which(name))]
    return next((path for path in candidates if path.is_file()), None)


def executable(playwright, channel):
    if channel == "chromium":
        return Path(playwright.chromium.executable_path)
    if channel in ("msedge", "chrome") and (path := installed_browser(channel)):
        return path
    raise ValueError("Для desktop нужен установленный msedge, chrome или канал chromium")


class DesktopBrowser:
    def __init__(self):
        self.process = self.connection = self.job = None
        self.windows = _Windows() if os.name == "nt" else None
        self.hidden: dict[int, int] = {}  # CDP windowId -> HWND of a chat window
        self.targets: dict[object, str] = {}  # Playwright page -> CDP targetId

    async def start(self, playwright, profile, channel, width, height):
        binary = executable(playwright, channel)
        profile.mkdir(parents=True, exist_ok=True)
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        args = [str(binary), f"--user-data-dir={profile}", "--profile-directory=Default",
                "--remote-debugging-address=127.0.0.1", f"--remote-debugging-port={port}",
                "--no-first-run", "--no-default-browser-check", "--start-minimized",
                "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
                f"--window-size={width + 20},{height + 100}", "about:blank"]
        options = {}
        if os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = 0  # background window; the WebApp streams the page
            options = {"startupinfo": startup, "creationflags": subprocess.CREATE_NO_WINDOW}
        self.process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, **options)
        if os.name == "nt":
            self.job = _WindowsJob(self.process)
        deadline = asyncio.get_running_loop().time() + 25
        while asyncio.get_running_loop().time() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError("Edge завершился при запуске. Закройте отдельное окно входа с профилем WebApp.")
            try:
                self.connection = await playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}", timeout=1500)
            except Exception:
                await asyncio.sleep(.2)
                continue
            if not self.connection.contexts:
                raise RuntimeError("Edge не предоставил профиль браузера")
            return self.connection.contexts[0]
        raise RuntimeError("Не удалось подключить трансляцию к Edge за 25 секунд")

    async def target_id(self, context, page):
        if page not in self.targets:
            session = await context.new_cdp_session(page)
            try:
                self.targets[page] = (await session.send("Target.getTargetInfo"))["targetInfo"]["targetId"]
            finally:
                await session.detach()
        return self.targets[page]

    async def new_window(self, context, width, height):
        """Open a separate window off screen and hide it like the launch window.

        A minimized window is restored by tab activation and popups, and steals the
        foreground; a hidden normal window stays hidden and keeps rendering.
        """
        marker = "webapp-window-" + secrets.token_hex(8)
        session = await self.connection.new_browser_cdp_session()
        try:
            target = (await session.send("Target.createTarget", {
                "url": f"data:text/html,<title>{marker}</title>", "newWindow": True,
                "left": OFFSCREEN, "top": OFFSCREEN, "width": width + 20, "height": height + 100}))["targetId"]
            window = (await session.send("Browser.getWindowForTarget", {"targetId": target}))["windowId"]
        finally:
            await session.detach()
        if self.windows:
            for _ in range(60):
                found = self.windows.find(self.process.pid, marker)
                if found:
                    self.hidden[window] = found[0]
                    self.windows.hide(self.process.pid, found[0])
                    break
                await asyncio.sleep(.05)
            else:
                log.warning("Browser window stays off screen but was not hidden")
        for _ in range(200):
            for page in context.pages:
                try:
                    if not page.is_closed() and await self.target_id(context, page) == target:
                        return page
                except Exception:
                    continue  # another window closed during the lookup
            await asyncio.sleep(.05)
        raise RuntimeError("Edge не открыл окно браузера для чата")

    async def conceal(self, context, page):
        """Keep chat windows off the PC screen after a site opens a tab or a popup window."""
        try:
            target = await self.target_id(context, page)
            session = await self.connection.new_browser_cdp_session()
            try:
                info = await session.send("Browser.getWindowForTarget", {"targetId": target})
                if info["windowId"] not in self.hidden:
                    if info["bounds"].get("windowState", "normal") != "normal":
                        await session.send("Browser.setWindowBounds", {"windowId": info["windowId"],
                                                                         "bounds": {"windowState": "normal"}})
                    await session.send("Browser.setWindowBounds", {"windowId": info["windowId"],
                                                                     "bounds": {"left": OFFSCREEN, "top": OFFSCREEN}})
            finally:
                await session.detach()
        except Exception:
            log.debug("Cannot move a browser popup off screen", exc_info=True)
        self.hide_all()

    def hide_all(self):
        if self.windows and self.process:
            for window, hwnd in list(self.hidden.items()):
                if self.windows.owner(hwnd) != self.process.pid:
                    del self.hidden[window]  # the chat window was closed
                else:
                    self.windows.hide(self.process.pid, hwnd)

    def forget(self, page):
        self.targets.pop(page, None)

    async def close(self):
        try:
            if self.connection and self.connection.is_connected():
                try:
                    session = await self.connection.new_browser_cdp_session()
                    await asyncio.wait_for(session.send("Browser.close"), 5)
                except Exception:
                    pass  # Browser.close can disconnect before acknowledging.
            elif self.process and self.process.poll() is None:
                self.process.terminate()
            if self.process and self.process.poll() is None:
                try:
                    await asyncio.to_thread(self.process.wait, timeout=8)
                except subprocess.TimeoutExpired:
                    self.process.terminate()
                    try:
                        await asyncio.to_thread(self.process.wait, timeout=3)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        await asyncio.to_thread(self.process.wait, timeout=3)
        finally:
            if self.job:
                self.job.close()
            self.process = self.connection = self.job = None
            self.hidden.clear()
            self.targets.clear()
