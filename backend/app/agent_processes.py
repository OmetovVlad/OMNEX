"""Журнал процессов агентов (Claude Code, Codex), запущенных сервером: `data/agent-processes.json`.

Сервер может закончиться, не закрыв своих агентов: при падении, принудительном завершении или обновлении
из интерфейса (`os._exit`). Агент без работы сам выходит, когда закрывается его stdin, а агент с фоновыми
задачами продолжает работать. Новый сервер возобновляет прерванную сессию вторым процессом, и оба правят
одну папку. Поэтому при старте, до возобновления чатов, `reap()` завершает процессы прошлого сервера.

Процесс опознаётся по номеру, времени старта и имени: номер мог достаться чужой программе. Процессы
сервера, который ещё работает (например, данные скопировали для второго экземпляра), не трогаем.
Программы, которые агент запустил отдельно от себя, в дерево его процессов не входят и продолжают работать.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
from pathlib import Path

import psutil

from .accounts import NO_WINDOW
from .infrastructure.json_storage import save_json

log = logging.getLogger(__name__)

SAME_START = 2.0  # секунд: на Linux время старта считается от времени загрузки и может немного сдвинуться
KILL_TIMEOUT = 5.0


def _describe(pid: int) -> dict | None:
    try:
        process = psutil.Process(pid)
        return {"pid": pid, "started": process.create_time(), "name": process.name()}
    except psutil.Error:
        return None


def _find(record: object) -> psutil.Process | None:
    """Тот самый процесс из записи, если он ещё работает."""
    try:
        process = psutil.Process(record["pid"])
        same = abs(process.create_time() - record["started"]) < SAME_START and process.name() == record["name"]
        return process if same and process.status() != psutil.STATUS_ZOMBIE else None
    except (psutil.Error, KeyError, TypeError, ValueError):
        return None


def _git_bash_commands(family: list[psutil.Process]) -> list[psutil.Process]:
    """Команды Git Bash, которых нет в дереве процессов Windows.

    Программа, запущенная из bash, получает в Windows родителем промежуточный процесс, который сразу
    заканчивается, — связь с агентом теряется, и сборка или сервер работали бы дальше. Настоящего родителя
    знает ps из той же папки Git. Запущенное отдельно (nohup из закрытой оболочки) числится там за номером 1.
    """
    known = {p.pid for p in family}
    tools = set()
    for process in family:
        try:
            tool = Path(process.exe()).with_name("ps.exe")
        except psutil.Error:
            continue
        if tool.is_file():
            tools.add(tool)
    found = []
    for tool in tools:
        try:
            out = subprocess.run([str(tool), "-e"], capture_output=True, creationflags=NO_WINDOW, timeout=KILL_TIMEOUT).stdout
        except (OSError, subprocess.SubprocessError):
            log.exception("Не удалось получить список команд Git Bash")
            continue
        rows = []  # (pid, ppid, номер в Windows)
        for line in out.decode("utf-8", "replace").splitlines():
            columns = line.split()
            if columns and not columns[0].isdigit():
                columns = columns[1:]  # отметка состояния перед номером или заголовок
            if len(columns) > 3 and all(c.isdigit() for c in columns[:4]):
                rows.append((columns[0], columns[1], int(columns[3])))
        while True:
            shells = {pid for pid, _, winpid in rows if winpid in known}
            new = [winpid for _, parent, winpid in rows if parent in shells and winpid not in known]
            if not new:
                break
            for winpid in new:
                known.add(winpid)
                try:
                    process = psutil.Process(winpid)
                    branch = [process, *process.children(recursive=True)]
                except psutil.Error:
                    continue
                found += branch
                known.update(p.pid for p in branch)
    return found


class AgentProcesses:
    def __init__(self, path: Path):
        self.path = path
        self.server = _describe(os.getpid())
        self._mine: set[int] = set()
        self._lock = threading.Lock()

    def add(self, pid: int | None, sid: str) -> None:
        """Запомнить процесс агента сессии. Можно звать из любого потока."""
        process = _describe(pid) if pid else None
        if process is None:
            return
        with self._lock:
            self._mine.add(pid)
            self._save([r for r in self._read() if r.get("pid") != pid] + [{**process, "sid": sid, "server": self.server}])

    def release(self, pid: int | None) -> None:
        """Агент закрыт. Если процесс почему-то ещё работает, запись остаётся: его завершит следующий сервер."""
        with self._lock:
            if pid not in self._mine:
                return
            records = self._read()
            if any(r.get("pid") == pid and _find(r) for r in records):
                return
            self._mine.discard(pid)
            self._save([r for r in records if r.get("pid") != pid])

    def reap(self) -> list[str]:
        """Завершить агентов прошлого сервера вместе с их командами. Возвращает sid их сессий."""
        with self._lock:
            records = self._read()
            keep = [r for r in records if self._in_use(r)]
            orphans = [(r, process) for r in records if r not in keep and (process := _find(r))]
            if orphans:
                keep += self._kill(orphans)
            if keep != records:
                self._save(keep)
            return [str(r.get("sid")) for r, _ in orphans]

    def _in_use(self, record: dict) -> bool:
        """Процесс наш или другого живого сервера. Свой номер у записи прошлого запуска — после exec (Linux, macOS)."""
        if record.get("pid") in self._mine:
            return True
        server = _find(record.get("server"))
        return server is not None and server.pid != os.getpid()

    @staticmethod
    def _kill(orphans: list[tuple[dict, psutil.Process]]) -> list[dict]:
        """Завершает деревья процессов, возвращает записи тех, кто не завершился."""
        me = psutil.Process()
        protected = {me.pid, *(p.pid for p in me.parents())}  # сервер могли запустить из чата самого агента
        family = []
        for record, process in orphans:
            log.warning("Агент сессии %s (pid %d) пережил прошлый сервер — завершаю", record.get("sid"), process.pid)
            try:
                family += [process, *process.children(recursive=True)]
            except psutil.Error:
                family.append(process)
        if os.name == "nt":
            family += _git_bash_commands(family)
        family = [p for p in dict.fromkeys(family) if p.pid not in protected]
        for process in family:
            try:
                process.kill()
            except psutil.NoSuchProcess:
                pass
            except psutil.Error as exc:
                log.warning("Процесс %d не завершён: %s", process.pid, exc)
        psutil.wait_procs(family, timeout=KILL_TIMEOUT)
        return [record for record, _ in orphans if _find(record)]

    def _read(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            return []
        return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []

    def _save(self, records: list[dict]) -> None:
        try:
            save_json(self.path, records)
        except OSError:
            log.exception("Не удалось сохранить журнал процессов агентов")
