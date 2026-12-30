"""Локальные процессы Windows для панели Argus. У MCP нет доступа к этим операциям."""
from __future__ import annotations

import ctypes
import os
from contextlib import closing
from pathlib import Path

import psutil

from app.core import exceptions as errors

if os.name == "nt":
    from ctypes import wintypes as w

    import pywintypes
    import win32api
    import win32con
    import win32event
    import win32security

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.IsProcessCritical.argtypes = [w.HANDLE, ctypes.POINTER(w.BOOL)]
    _kernel.IsProcessCritical.restype = w.BOOL
    _kernel.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
    _kernel.GetProcessTimes.restype = w.BOOL


def _identity(handle) -> tuple:
    with closing(win32security.OpenProcessToken(handle, win32con.TOKEN_QUERY)) as token:
        info = win32security.GetTokenInformation
        return (info(token, win32security.TokenUser)[0], info(token, win32security.TokenSessionId),
                info(token, win32security.TokenElevation))


def _started(handle) -> str:
    # FILETIME в единицах 100 нс. Строка сохраняет все разряды при передаче через JS.
    times = [w.FILETIME() for _ in range(4)]
    if not _kernel.GetProcessTimes(int(handle), *times):
        raise ctypes.WinError(ctypes.get_last_error())
    return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)


def _protected() -> set[int]:
    # Включает супервизор, встроенный браузер, агентов и их вспомогательные процессы.
    me = psutil.Process()
    return {me.pid, *(p.pid for p in me.parents()), *(p.pid for p in me.children(recursive=True))}


def _reason(pid: int, exe: Path, elevated: bool, protected: set[int], windows: Path) -> str | None:
    name = exe.name.lower()
    if name == "argus.exe":
        return "Argus"
    if pid in protected or name.startswith(("claude", "codex")) or name in {"cloudflared.exe", "ssh.exe"}:
        return "Служебный процесс"
    if exe.is_relative_to(windows):
        return "Компонент Windows"
    if elevated:
        return "Повышенные права"
    return None


class Processes:
    def __init__(self):
        self.owner = _identity(win32api.GetCurrentProcess())[:2]
        self.windows = Path(win32api.GetWindowsDirectory())
        self.protected = _protected()

    def inspect(self, handle, pid: int) -> dict:
        user, session, elevated = _identity(handle)
        if not session or (user, session) != self.owner:
            raise errors.AccessDenied("Процесс принадлежит другому пользователю или сеансу Windows.")
        proc = psutil.Process(pid)
        exe = Path(proc.exe())
        if not exe.is_absolute():
            raise errors.AccessDenied("Не удалось проверить путь к программе.")
        critical = w.BOOL()
        if not _kernel.IsProcessCritical(int(handle), ctypes.byref(critical)):
            raise ctypes.WinError(ctypes.get_last_error())
        reason = "Критический процесс" if critical.value else _reason(
            pid, exe, elevated, self.protected, self.windows)
        return {"pid": pid, "name": exe.name, "started": _started(handle), "blocked": reason,
                "memoryMiB": round(proc.memory_info().rss / 1024**2, 1)}

    def rows(self) -> list[dict]:
        rows = []
        for pid in psutil.pids():
            try:
                with closing(win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)) as handle:
                    rows.append(self.inspect(handle, pid))
            except (errors.AppError, psutil.Error, pywintypes.error, OSError):
                # Чужие, недоступные и уже завершённые процессы не попадают в список.
                continue
        return sorted(rows, key=lambda row: -row["memoryMiB"])

    def stop(self, pid: int, name: str, started: str) -> None:
        # Один дескриптор от проверки времени запуска до ожидания выхода. Повторное
        # использование PID не должно приводить к завершению нового процесса.
        access = win32con.PROCESS_QUERY_LIMITED_INFORMATION | win32con.PROCESS_TERMINATE | win32con.SYNCHRONIZE
        stale = errors.Conflict("Процесс уже завершился или сменился. Обновите список.")
        try:
            with closing(win32api.OpenProcess(access, False, pid)) as handle:
                row = self.inspect(handle, pid)
                if row["started"] != started or row["name"] != name:
                    raise stale
                if row["blocked"]:
                    raise errors.AccessDenied(f"Завершение запрещено. {row['blocked']}.")
                if win32event.WaitForSingleObject(handle, 0) != win32event.WAIT_TIMEOUT:
                    raise stale
                win32api.TerminateProcess(handle, 1)
                if win32event.WaitForSingleObject(handle, 3000) != win32event.WAIT_OBJECT_0:
                    raise errors.IntegrationTimeout("Windows ещё не подтвердила завершение. Обновите список.")
        except psutil.NoSuchProcess:
            raise stale from None
        except (psutil.Error, pywintypes.error, OSError) as exc:
            if getattr(exc, "winerror", None) == 87:  # ERROR_INVALID_PARAMETER у исчезнувшего PID
                raise stale from None
            raise errors.AccessDenied("Windows не разрешила проверить или завершить процесс.") from None
