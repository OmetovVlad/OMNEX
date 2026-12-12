"""Local dev stand for scenario runs: one process per port, started from the run's worktree."""
from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from ..accounts import NO_WINDOW, kill_process


def port_busy(port: int) -> bool:
    for host in ("127.0.0.1", "::1"):
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        try:
            with socket.socket(family, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.5)
                if sock.connect_ex((host, port)) == 0:
                    return True
        except OSError:
            continue
    return False


def responds(url: str) -> bool:
    try:
        with urlopen(url, timeout=5) as resp:
            return resp.status < 500
    except HTTPError as exc:
        return exc.code < 500
    except (URLError, TimeoutError, ConnectionError, OSError):
        return False


@dataclass
class Stand:
    run_id: str
    port: int
    url: str
    cwd: str
    process: subprocess.Popen | None = None
    log_path: Path | None = None
    started: float = field(default_factory=time.time)


class Stands:
    """Owns stand processes. A port belongs to at most one run at a time."""

    def __init__(self, logs: Path):
        self.logs = logs
        self.by_port: dict[int, Stand] = {}
        self.locks: dict[int, asyncio.Lock] = {}

    def owner(self, port: int) -> str | None:
        stand = self.by_port.get(port)
        return stand.run_id if stand else None

    def of_run(self, run_id: str) -> Stand | None:
        return next((s for s in self.by_port.values() if s.run_id == run_id), None)

    def alive(self, stand: Stand) -> bool:
        return stand.process is not None and stand.process.poll() is None

    def blocker(self, run_id: str, port: int) -> str | None:
        """Why the port is not available for this run, or None."""
        stand = self.by_port.get(port)
        if stand and stand.run_id != run_id:
            return "run"
        if stand is None and port_busy(port):
            return "external"
        return None

    async def start(self, run_id: str, cwd: str, cfg: dict, env: dict, log) -> Stand:
        port, url = cfg["port"], cfg["url"]
        lock = self.locks.setdefault(port, asyncio.Lock())
        async with lock:
            current = self.by_port.get(port)
            if current and current.run_id == run_id:
                if self.alive(current) and os.path.normcase(current.cwd) == os.path.normcase(cwd):
                    return current
                await self._kill(current)
            elif current:
                raise RuntimeError(f"Порт {port} занят стендом другого прогона")
            elif port_busy(port):
                raise RuntimeError(f"Порт {port} занят другим процессом")
            self.logs.mkdir(parents=True, exist_ok=True)
            log_path = self.logs / f"{run_id}-stand.log"
            stream = open(log_path, "ab")
            stream.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} {cfg['command']} в {cwd}\n".encode("utf-8"))
            stream.flush()
            process = subprocess.Popen(cfg["command"], cwd=cwd, shell=True, stdout=stream, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL, env={**os.environ, **env, **cfg.get("env", {})},
                                       creationflags=NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                                       start_new_session=os.name != "nt")
            stream.close()
            stand = Stand(run_id, port, url, cwd, process, log_path)
            self.by_port[port] = stand
            log(f"Стенд запускается: {cfg['command']} → {url}")
        deadline = time.monotonic() + cfg.get("startup_timeout", 300)
        while time.monotonic() < deadline:
            if process.poll() is not None:
                await self.stop(run_id)
                raise RuntimeError(f"Стенд завершился при запуске (код {process.returncode}). Лог: {log_path}\n{self.tail(log_path)}")
            if await asyncio.to_thread(responds, url):
                log(f"Стенд отвечает: {url}")
                return stand
            await asyncio.sleep(3)
        await self.stop(run_id)
        raise RuntimeError(f"Стенд не ответил за {cfg.get('startup_timeout', 300)} с. Лог: {log_path}\n{self.tail(log_path)}")

    async def stop(self, run_id: str) -> bool:
        stopped = False
        for port, stand in list(self.by_port.items()):
            if stand.run_id == run_id:
                await self._kill(stand)
                self.by_port.pop(port, None)
                stopped = True
        return stopped

    async def _kill(self, stand: Stand) -> None:
        if stand.process and stand.process.poll() is None:
            await asyncio.to_thread(kill_process, stand.process.pid)
            try:
                await asyncio.wait_for(asyncio.to_thread(stand.process.wait), 10)
            except (TimeoutError, asyncio.TimeoutError):
                pass

    async def close(self) -> None:
        for run_id in {s.run_id for s in self.by_port.values()}:
            await self.stop(run_id)

    @staticmethod
    def tail(path: Path | None, size: int = 2000) -> str:
        if not path or not path.exists():
            return ""
        data = path.read_bytes()[-size:]
        return data.decode("utf-8", "replace")
