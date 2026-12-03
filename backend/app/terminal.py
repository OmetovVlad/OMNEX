"""Интерактивный PowerShell через ConPTY, один процесс на подключение."""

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


class PowerShell:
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

    def close(self) -> None:
        self.job.Close()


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
        return os.name == "nt" and cfg.terminal_enabled and cfg.cookie_secure and bool(cfg.totp_secret)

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
            pending = asyncio.create_task(asyncio.to_thread(PowerShell, cwd, cols, rows))
            try:
                shell = await asyncio.shield(pending)
            except asyncio.CancelledError:
                shell = await pending
                raise
            log.info("PowerShell открыт с %s", origin)
            await websocket.send_json({"type": "ready", "cwd": str(cwd)})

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
                        await asyncio.to_thread(shell.pty.write, data)
                    elif kind == "resize":
                        await asyncio.to_thread(shell.pty.set_size, *dimensions(message))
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
                    elif not shell.pty.isalive():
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
            log.exception("Сбой терминала PowerShell")
            await self.report_error(websocket, "Ошибка PowerShell" if shell else "Не удалось запустить PowerShell")
        finally:
            try:
                for task in tasks:
                    task.cancel()
                if shell:
                    await asyncio.to_thread(shell.close)
                    log.info("PowerShell закрыт")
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
