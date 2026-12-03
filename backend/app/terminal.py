"""Интерактивный терминал, один процесс на подключение.

Windows — PowerShell через ConPTY, macOS и Linux — оболочка пользователя ($SHELL) через pty.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi import WebSocket, WebSocketDisconnect

from . import auth
from .config import Config

log = logging.getLogger(__name__)
IDLE_SECONDS = 15 * 60
SESSION_SECONDS = 60 * 60
TICKET_SECONDS = 45
TELEGRAM_PROTOCOL = "omnex-terminal-v1"
MAX_INPUT = 4096
MAX_MESSAGE = 32 * 1024
SHELL_ENV = frozenset("""
    APPDATA COMMONPROGRAMFILES COMSPEC HOMEDRIVE HOMEPATH LOCALAPPDATA OS PATH PATHEXT
    PROGRAMDATA PROGRAMFILES PROGRAMFILES(X86) PUBLIC SYSTEMDRIVE SYSTEMROOT
    TEMP TMP USERDOMAIN USERNAME USERPROFILE WINDIR
""".split())


class TerminalError(ValueError):
    pass


POSIX_ENV = frozenset("HOME LANG LC_ALL LC_CTYPE LOGNAME PATH SHELL TMPDIR USER".split())


class PowerShell:
    name = "PowerShell"

    def __init__(self, cwd: Path, cols: int, rows: int):
        import psutil
        import win32api
        import win32con
        import win32job
        from winpty import Backend, PTY

        executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        env = "\0".join(f"{key}={value}" for key, value in sorted(os.environ.items()) if key.upper() in SHELL_ENV) + "\0\0"
        self.pty = PTY(cols, rows, backend=Backend.ConPTY)
        self.job = win32job.CreateJobObject(None, "")
        try:
            limits = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
            limits["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, limits)
            cmdline = ' -NoLogo -NoProfile -NoExit -Command "if (Get-Module PSReadLine) { Set-PSReadLineOption -HistorySaveStyle SaveNothing }"'
            if not self.pty.spawn(str(executable), cmdline=cmdline, cwd=str(cwd), env=env):
                raise OSError("PowerShell did not start")
            try:
                process = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, self.pty.pid)
                try:
                    win32job.AssignProcessToJobObject(self.job, process)
                finally:
                    process.Close()
            except Exception:
                try:
                    psutil.Process(self.pty.pid).kill()
                except psutil.NoSuchProcess:
                    pass
                raise
        except BaseException:
            self.job.Close()
            raise

    def read(self) -> str:
        from winpty import WinptyError

        chunks = []
        size = 0
        for _ in range(128):
            try:
                chunk = self.pty.read(blocking=False)
            except WinptyError:
                if self.pty.isalive():
                    raise
                break
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size >= 32768:
                break
        return "".join(chunks)

    def write(self, data: str) -> None:
        self.pty.write(data)

    def resize(self, cols: int, rows: int) -> None:
        self.pty.set_size(cols, rows)

    def alive(self) -> bool:
        return self.pty.isalive()

    def close(self) -> None:
        self.job.Close()


class PosixShell:
    """Оболочка пользователя в псевдотерминале; своя сессия, чтобы закрыть её вместе с потомками."""

    def __init__(self, cwd: Path, cols: int, rows: int):
        import codecs
        import fcntl
        import pty
        import subprocess
        import termios

        shell = os.environ.get("SHELL") or ""
        if not (os.path.isabs(shell) and os.access(shell, os.X_OK)):
            shell = next((s for s in ("/bin/zsh", "/bin/bash", "/bin/sh") if os.access(s, os.X_OK)), "/bin/sh")
        self.name = Path(shell).name
        env = {key: value for key, value in os.environ.items() if key in POSIX_ENV}
        env.update(SHELL=shell, TERM="xterm-256color", COLORTERM="truecolor", HISTFILE="/dev/null")
        env.setdefault("LANG", "C.UTF-8")
        master, slave = pty.openpty()
        try:
            self._winsize(master, cols, rows)

            def controlling_tty() -> None:  # после setsid: pty становится управляющим терминалом
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)

            self.proc = subprocess.Popen([shell, "-l"], stdin=slave, stdout=slave, stderr=slave, cwd=str(cwd), env=env,
                                         start_new_session=True, preexec_fn=controlling_tty, close_fds=True)
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        os.set_blocking(master, False)
        self.fd = master
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    @staticmethod
    def _winsize(fd: int, cols: int, rows: int) -> None:
        import fcntl
        import struct
        import termios

        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def read(self) -> str:
        chunks = []
        size = 0
        while size < 32768:
            try:
                chunk = os.read(self.fd, 8192)
            except BlockingIOError:
                break
            except OSError:  # EIO: оболочка завершилась и закрыла pty
                break
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return self.decoder.decode(b"".join(chunks))

    def write(self, data: str) -> None:
        payload = data.encode("utf-8")
        while payload:
            try:
                payload = payload[os.write(self.fd, payload):]
            except BlockingIOError:
                time.sleep(.01)

    def resize(self, cols: int, rows: int) -> None:
        self._winsize(self.fd, cols, rows)  # ядро само пошлёт SIGWINCH

    def alive(self) -> bool:
        return self.proc.poll() is None

    def close(self) -> None:
        import signal

        import psutil

        try:
            family = [*psutil.Process(self.proc.pid).children(recursive=True)]
        except psutil.Error:
            family = []
        try:
            os.killpg(self.proc.pid, signal.SIGHUP)
        except OSError:
            pass
        try:
            self.proc.wait(2)
        except Exception:
            pass
        for process in family:  # фоновые задачи из других групп процессов
            try:
                process.kill()
            except psutil.Error:
                pass
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            self.proc.wait(2)
        except Exception:
            pass
        os.close(self.fd)


def open_shell(cwd: Path, cols: int, rows: int) -> PowerShell | PosixShell:
    return PowerShell(cwd, cols, rows) if os.name == "nt" else PosixShell(cwd, cols, rows)


def dimensions(message: dict) -> tuple[int, int]:
    cols, rows = message.get("cols"), message.get("rows")
    if type(cols) is not int or type(rows) is not int or not (2 <= cols <= 500 and 1 <= rows <= 250):
        raise TerminalError("Недопустимый размер терминала")
    return cols, rows


async def receive(websocket: WebSocket) -> dict:
    frame = await websocket.receive()
    if frame["type"] == "websocket.disconnect":
        raise WebSocketDisconnect(frame["code"])
    raw = frame.get("text")
    if not isinstance(raw, str) or len(raw) > MAX_MESSAGE:
        raise TerminalError("Недопустимый пакет терминала")
    try:
        message = json.loads(raw)
    except (ValueError, RecursionError):
        message = None
    if not isinstance(message, dict):
        raise TerminalError("Недопустимый пакет терминала")
    return message


def working_directory(cfg: Config, start: dict) -> Path:
    requested = start.get("cwd")
    if requested is None:
        return Path.home()
    if not isinstance(requested, str) or len(requested) > 1024:
        raise TerminalError("Недопустимая папка терминала")
    try:
        path = Path(requested)
        if path.is_absolute():
            path = path.resolve(strict=True)
            if path.is_dir() and cfg.path_allowed(str(path)):
                return path
    except (OSError, ValueError):
        pass
    raise TerminalError("Папка чата не найдена или недоступна")


@dataclass(frozen=True)
class TerminalTicket:
    secret: str
    token: str
    origin: str
    expires: float


class TerminalAccess:
    def __init__(self):
        self.active: tuple[str, asyncio.Event] | None = None
        self.pending: TerminalTicket | None = None

    @staticmethod
    def available(cfg: Config) -> bool:
        return (os.name == "nt" or hasattr(os, "openpty")) and cfg.terminal_enabled and cfg.cookie_secure and bool(cfg.totp_secret)

    def authorized(self, cfg: Config, token: str | None) -> bool:
        return (self.available(cfg)
                and auth.check_token(cfg.secret_key, token, cfg.auth_user, require_mfa=True))

    def telegram_authorized(self, cfg: Config, token: str | None) -> bool:
        return (self.available(cfg) and bool(cfg.tg_bot_token and cfg.tg_allowed_ids)
                and auth.check_token(cfg.secret_key, token, cfg.auth_user, telegram_ids=cfg.tg_allowed_ids))

    def issue_ticket(self, token: str, origin: str) -> str:
        secret = secrets.token_urlsafe(32)
        self.pending = TerminalTicket(secret, token, origin, time.monotonic() + TICKET_SECONDS)
        return secret

    def take_ticket(self, origin: str, protocols: list[str]) -> str | None:
        ticket = self.pending
        if ticket is None:
            return None
        if ticket.expires <= time.monotonic():
            self.pending = None
            return None
        if (origin != ticket.origin or len(protocols) != 2 or protocols[0] != TELEGRAM_PROTOCOL
                or not protocols[1].isascii() or not secrets.compare_digest(ticket.secret, protocols[1])):
            return None
        self.pending = None
        return ticket.token

    def logout(self, token: str | None) -> None:
        if self.pending and self.pending.token == token:
            self.pending = None
        if self.active and self.active[0] == token:
            self.active[1].set()

    async def connect(self, websocket: WebSocket, cfg: Config, *, telegram: bool = False) -> None:
        origin = websocket.headers.get("origin")
        if not origin or origin not in cfg.allowed_origins:
            await websocket.close(code=4403)
            return
        if telegram:
            if not origin.startswith("https://"):
                await websocket.close(code=4403)
                return
            token = self.take_ticket(origin, websocket.scope.get("subprotocols", []))
            protocol = TELEGRAM_PROTOCOL
            authorized = self.telegram_authorized
        else:
            token = websocket.cookies.get(auth.COOKIE_NAME)
            protocol = None
            authorized = self.authorized
        if not token or not authorized(cfg, token):
            await websocket.close(code=4403)
            return
        if self.active:
            await websocket.accept(subprotocol=protocol)
            await websocket.send_json({"type": "error", "text": "Терминал уже открыт в другой вкладке"})
            await websocket.close(code=4409)
            return

        stopped = asyncio.Event()
        self.active = (token, stopped)
        shell = None
        tasks = set()
        code = 1000
        try:
            await websocket.accept(subprotocol=protocol)
            start = await asyncio.wait_for(receive(websocket), 10)
            if start.get("type") != "start":
                raise TerminalError("Ожидался запуск терминала")
            cols, rows = dimensions(start)
            cwd = await asyncio.to_thread(working_directory, cfg, start)
            if stopped.is_set() or not authorized(cfg, token):
                raise TerminalError("Сеанс входа завершён")
            pending = asyncio.create_task(asyncio.to_thread(open_shell, cwd, cols, rows))
            try:
                shell = await asyncio.shield(pending)
            except asyncio.CancelledError:
                shell = await pending
                raise
            log.info("Терминал %s открыт с %s", shell.name, origin)
            await websocket.send_json({"type": "ready", "cwd": str(cwd), "shell": shell.name})

            clock = asyncio.get_running_loop().time
            started = last_input = clock()
            acknowledged = asyncio.Event()

            async def read_input() -> None:
                nonlocal last_input
                while True:
                    message = await receive(websocket)
                    kind = message.get("type")
                    if kind == "input":
                        data = message.get("data")
                        if not isinstance(data, str) or not data or len(data) > MAX_INPUT:
                            raise TerminalError("Недопустимый ввод терминала")
                        last_input = clock()
                        await asyncio.to_thread(shell.write, data)
                    elif kind == "resize":
                        await asyncio.to_thread(shell.resize, *dimensions(message))
                    elif kind == "ack":
                        acknowledged.set()
                    else:
                        raise TerminalError("Неизвестный пакет терминала")

            async def send_output() -> None:
                while True:
                    output = await asyncio.to_thread(shell.read)
                    if output:
                        acknowledged.clear()
                        await websocket.send_json({"type": "output", "data": output})
                        await asyncio.wait_for(acknowledged.wait(), 20)
                    elif not shell.alive():
                        await websocket.send_json({"type": "exit"})
                        return
                    await asyncio.sleep(.035)

            async def watch_session() -> None:
                while not stopped.is_set() and authorized(cfg, token):
                    now = clock()
                    if now - last_input >= IDLE_SECONDS or now - started >= SESSION_SECONDS:
                        raise TerminalError("Истекло время работы терминала")
                    try:
                        await asyncio.wait_for(stopped.wait(), 1)
                    except TimeoutError:
                        pass
                raise TerminalError("Сеанс входа завершён")

            tasks = {asyncio.create_task(task()) for task in (read_input, send_output, watch_session)}
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except WebSocketDisconnect:
            pass
        except (TerminalError, TimeoutError) as exc:
            code = 1008
            await self.report_error(websocket, str(exc) or "Терминал не отвечает")
        except Exception:
            code = 1011
            log.exception("Сбой терминала")
            await self.report_error(websocket, "Ошибка терминала" if shell else "Не удалось запустить терминал")
        finally:
            try:
                for task in tasks:
                    task.cancel()
                if shell:
                    await asyncio.to_thread(shell.close)
                    log.info("Терминал закрыт")
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)
                await websocket.close(code=code)
            except (RuntimeError, WebSocketDisconnect, OSError):
                pass
            finally:
                self.active = None

    @staticmethod
    async def report_error(websocket: WebSocket, message: str) -> None:
        try:
            await asyncio.wait_for(websocket.send_json({"type": "error", "text": message}), 1)
        except (TimeoutError, RuntimeError, WebSocketDisconnect, OSError):
            pass
