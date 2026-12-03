"""Задания по расписанию Claude Desktop — двусторонняя синхронизация.

Desktop хранит задания так (выяснено по коду приложения):
  <userData>/claude-code-sessions/<accountId>/<orgId>/scheduled-tasks.json — список заданий;
  ~/.claude/scheduled-tasks/<id>/SKILL.md — промпт задания (frontmatter: name, description, model).

Desktop читает список только при запуске и держит в памяти, поэтому:
  * Desktop → WebApp: просто читаем файлы (и следим за их изменением);
  * правка только промпта — пишем SKILL.md, Desktop прочтёт его при следующем запуске задания;
  * создание/удаление/расписание/вкл-выкл — закрываем Desktop, пишем файл, запускаем Desktop снова.
    Несколько правок подряд применяются за один перезапуск.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from croniter import croniter

from .config import PERMISSION_MODES, Config

log = logging.getLogger(__name__)

DAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
LOCAL = Path(os.environ.get("LOCALAPPDATA", ""))
LAUNCH_TASK = "ClaudeDesktopStart"  # задача Планировщика, запускающая Desktop через ClaudeViaProxy
DEBOUNCE = 3.0

TRANSLIT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                    ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t",
                     "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


# ---------- расписание: наш конструктор ⇄ cron/fireAt Desktop ----------
def schedule_to_desktop(s: dict) -> dict:
    """{'kind': ...} → {'cronExpression': ...} или {'fireAt': ms}."""
    kind = s.get("kind")
    if kind == "once":
        try:
            at = datetime.fromisoformat(str(s.get("at"))).timestamp()
        except ValueError:
            raise ValueError("Неверная дата запуска") from None
        if at <= time.time():
            raise ValueError("Время запуска уже прошло")
        return {"fireAt": int(at * 1000)}
    if kind in ("daily", "weekly"):
        h, m = (int(x) for x in str(s.get("time", "09:00")).split(":"))
        if not (0 <= h < 24 and 0 <= m < 60):
            raise ValueError("Неверное время")
        if kind == "daily":
            return {"cronExpression": f"{m} {h} * * *"}
        days = sorted({int(d) for d in s.get("days") or []})
        if not days or any(d < 0 or d > 6 for d in days):
            raise ValueError("Выберите дни недели")
        return {"cronExpression": f"{m} {h} * * " + ",".join(str((d + 1) % 7) for d in days)}
    if kind == "hours":
        n, m = int(s.get("every", 1)), int(s.get("minute", 0))
        if not (1 <= n <= 23 and 0 <= m < 60):
            raise ValueError("Интервал в часах: от 1 до 23")
        return {"cronExpression": f"{m} */{n} * * *" if n > 1 else f"{m} * * * *"}
    if kind == "minutes":
        n = int(s.get("every", 30))
        if not 5 <= n <= 59:
            raise ValueError("Интервал в минутах: от 5 до 59")
        return {"cronExpression": f"*/{n} * * * *"}
    if kind == "cron":
        expr = str(s.get("expr", "")).strip()
        if not croniter.is_valid(expr) or len(expr.split()) != 5:
            raise ValueError("Неверное cron-выражение (нужно 5 полей)")
        return {"cronExpression": expr}
    raise ValueError("Неизвестный тип расписания")


def schedule_from_desktop(t: dict) -> dict:
    if t.get("fireAt"):
        return {"kind": "once", "at": datetime.fromtimestamp(t["fireAt"] / 1000).strftime("%Y-%m-%dT%H:%M")}
    expr = (t.get("cronExpression") or "").strip()
    p = expr.split()
    if len(p) == 5 and p[2] == "*" and p[3] == "*" and p[0].isdigit():
        mm = int(p[0])
        if p[1].isdigit():
            time_ = f"{int(p[1]):02d}:{mm:02d}"
            if p[4] == "*":
                return {"kind": "daily", "time": time_}
            if re.fullmatch(r"[0-6](,[0-6])*", p[4]):
                return {"kind": "weekly", "time": time_, "days": sorted((int(d) - 1) % 7 for d in p[4].split(","))}
            if p[4] == "1-5":
                return {"kind": "weekly", "time": time_, "days": [0, 1, 2, 3, 4]}
        if p[1] == "*" and p[4] == "*":
            return {"kind": "hours", "every": 1, "minute": mm}
        if re.fullmatch(r"\*/\d+", p[1]) and p[4] == "*":
            return {"kind": "hours", "every": int(p[1][2:]), "minute": mm}
    if len(p) == 5 and re.fullmatch(r"\*/\d+", p[0]) and p[1:] == ["*"] * 4:
        return {"kind": "minutes", "every": int(p[0][2:])}
    return {"kind": "cron", "expr": expr}


def describe(s: dict) -> str:
    kind = s.get("kind")
    if kind == "daily":
        return f"Каждый день в {s['time']}"
    if kind == "weekly":
        days = s["days"]
        label = "по будням" if days == [0, 1, 2, 3, 4] else "по выходным" if days == [5, 6] else ", ".join(DAYS[d] for d in days)
        return f"{label.capitalize()} в {s['time']}"
    if kind == "hours":
        return "Каждый час" if s["every"] == 1 else f"Каждые {s['every']} ч"
    if kind == "minutes":
        return f"Каждые {s['every']} мин"
    if kind == "once":
        return "Однократно, " + datetime.fromisoformat(s["at"]).strftime("%d.%m.%Y %H:%M")
    return f"cron: {s.get('expr')}"


def next_run(t: dict) -> float | None:
    if not t.get("enabled"):
        return None
    if t.get("fireAt"):
        at = t["fireAt"] / 1000
        return at if at > time.time() else None
    expr = t.get("cronExpression")
    if not expr or not croniter.is_valid(expr):
        return None
    return croniter(expr, datetime.now()).get_next(datetime).timestamp()


def slugify(name: str) -> str:
    s = "".join(TRANSLIT.get(ch, ch) for ch in name.lower())
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:48].strip("-")
    return s or f"task-{uuid.uuid4().hex[:6]}"


# ---------- SKILL.md ----------
def read_skill(path: str) -> dict:
    try:
        text = Path(path).read_text("utf-8").replace("\r\n", "\n")
    except OSError:
        return {"description": "", "model": None, "prompt": "", "missing": True}
    meta: dict[str, str] = {}
    body = text
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if m:
        for line in m.group(1).split("\n"):
            k, _, v = line.partition(":")
            v = v.strip()
            if len(v) > 1 and v[0] == v[-1] == '"':
                v = v[1:-1]
            meta[k.strip()] = v
        body = m.group(2)
    return {"description": meta.get("description", ""), "model": meta.get("model"), "prompt": body.lstrip("\n")}


def skill_text(task_id: str, description: str, prompt: str, model: str | None) -> str:
    # тот же шаблон, что у Desktop (функция Q2a в коде приложения)
    desc = re.sub(r"[\r\n\u2028\u2029]+", " ", description).strip()
    return f"---\nname: {task_id}\ndescription: {desc}\n" + (f"model: {model}\n" if model else "") + f"---\n\n{prompt}"


# ---------- процессы Desktop ----------
def _ps(cmd: str) -> str:
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True,
                       encoding="utf-8", errors="ignore", creationflags=0x08000000)
    return r.stdout.strip()


DESKTOP_FILTER = ("Get-CimInstance Win32_Process -Filter \"Name='claude.exe'\" | "
                  "Where-Object { $_.ExecutablePath -like '*\\WindowsApps\\Claude_*\\app\\Claude.exe' -or "
                  "$_.ExecutablePath -like '*\\AnthropicClaude\\*' }")


def desktop_running() -> bool:
    return bool(_ps(DESKTOP_FILTER + " | Select-Object -First 1 -ExpandProperty ProcessId"))


def stop_desktop() -> None:
    """Закрывает только Claude Desktop (у Claude Code CLI исполняемый файл тоже claude.exe — его не трогаем)."""
    _ps(DESKTOP_FILTER + " | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    for _ in range(40):
        if not desktop_running():
            return
        time.sleep(0.5)
    raise RuntimeError("Claude Desktop не закрылся за 20 секунд")


def start_desktop() -> None:
    """Запуск через Планировщик: так Desktop не становится дочерним процессом бэкенда."""
    r = subprocess.run(["schtasks", "/Run", "/TN", LAUNCH_TASK], capture_output=True, text=True,
                       creationflags=0x08000000)
    if r.returncode != 0:
        raise RuntimeError(f"Не удалось запустить Claude Desktop: {r.stdout.strip() or r.stderr.strip()}")


def ensure_launch_task() -> None:
    """Задача Планировщика для запуска Desktop. Без ограничения времени: лаунчер ClaudeViaProxy
    держит прокси всё время, пока открыт Desktop, а по умолчанию задачи убиваются через 3 дня."""
    if subprocess.run(["schtasks", "/Query", "/TN", LAUNCH_TASK], capture_output=True,
                      creationflags=0x08000000).returncode == 0:
        return
    launcher = LOCAL / "ClaudeViaProxy" / "launch.vbs"
    if launcher.exists():
        exe, arg = "wscript.exe", f'"{launcher}"'
    else:  # без прокси — напрямую через оболочку приложений
        exe, arg = "explorer.exe", "shell:AppsFolder\\Claude_pzs8sxrjxfjjc!Claude"
    _ps(
        "$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances Parallel; "
        "$t = New-ScheduledTaskTrigger -Once -At ([datetime]'2030-01-01 23:59'); "
        f"$a = New-ScheduledTaskAction -Execute '{exe}' -Argument '{arg}'; "
        f"Register-ScheduledTask -TaskName {LAUNCH_TASK} -Action $a -Trigger $t -Settings $s -Force | Out-Null"
    )


# ---------- синхронизация ----------
class DesktopTasks:
    def __init__(self, cfg: Config, mgr: Any):
        self.cfg, self.mgr = cfg, mgr
        self.user_data = self._find_user_data()
        self.task_dir = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "scheduled-tasks"
        self.pending: list[Callable[[dict], None]] = []
        self.status: dict = {"state": "idle", "error": None, "at": None}
        self._apply_task: asyncio.Task | None = None
        self._watch_task: asyncio.Task | None = None
        self._mtime = 0.0
        self._lock = asyncio.Lock()
        self._pair: tuple[float, tuple[str, str] | None] | None = None
        # «Запустить сейчас» выполняется WebApp, а не Desktop: связь сессии с заданием храним сами
        self.runs_path = cfg.data_dir / "claude-job-runs.json"

    @staticmethod
    def _find_user_data() -> Path | None:
        env = os.getenv("DESKTOP_USER_DATA")
        if env:
            return Path(env)
        found = sorted((LOCAL / "Claude-Data").glob("claude_*"))
        return found[0] if found else None

    def pair(self) -> tuple[str, str] | None:
        acc, org = os.getenv("DESKTOP_ACCOUNT_ID"), os.getenv("DESKTOP_ORG_ID")
        if acc and org:
            return acc, org
        # лог Desktop весит мегабайты, а аккаунт меняется редко — не перечитываем его на каждый запрос
        if self._pair and time.monotonic() - self._pair[0] < 60:
            return self._pair[1]
        found = None
        logs = sorted((LOCAL / "Claude" / "Logs").glob("main*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        rx = re.compile(r"\[CCDScheduledTasks\] Initialized \{ accountId: '([\w-]+)', orgId: '([\w-]+)' \}")
        for p in logs:
            hits = rx.findall(p.read_text("utf-8", "ignore"))
            if hits:
                found = hits[-1]
                break
        self._pair = (time.monotonic(), found)
        return found

    def index_path(self) -> Path | None:
        pair = self.pair()
        if not (self.user_data and pair):
            return None
        return self.user_data / "claude-code-sessions" / pair[0] / pair[1] / "scheduled-tasks.json"

    def _read_index(self) -> dict:
        p = self.index_path()
        if not p or not p.exists():
            return {"scheduledTasks": []}
        try:
            data = json.loads(p.read_text("utf-8"))
        except ValueError:
            raise RuntimeError("Файл заданий Desktop повреждён") from None
        data.setdefault("scheduledTasks", [])
        return data

    def _write_index(self, data: dict) -> None:
        p = self.index_path()
        if not p:
            raise RuntimeError("Не найдены данные Claude Desktop")
        p.parent.mkdir(parents=True, exist_ok=True)
        backup = p.with_name("scheduled-tasks.webapp-backup.json")
        if p.exists():
            shutil.copy2(p, backup)
        tmp = p.with_suffix(".webapp-tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(p)

    def _webapp_runs(self) -> dict[str, list[dict]]:
        try:
            data = json.loads(self.runs_path.read_text("utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_webapp_runs(self, data: dict[str, list[dict]]) -> None:
        tmp = self.runs_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.runs_path)

    def record_run(self, task_id: str, sid: str) -> None:
        data = self._webapp_runs()
        data[task_id] = [{"at": time.time(), "sid": sid}, *data.get(task_id, [])][:30]
        self._write_webapp_runs(data)
        self.mgr.publish_all({"type": "jobs_changed"})

    def run_links(self) -> dict[str, dict]:
        """Сессия запуска → задание, чтобы WebApp показывал такие чаты внутри задания."""
        try:
            tasks = self._read_index()["scheduledTasks"]
        except RuntimeError:
            return {}
        names = {t["id"]: t.get("displayName") or t["id"] for t in tasks if t.get("id")}
        return {r["sid"]: {"id": tid, "engine": "claude", "name": names[tid]}
                for tid, runs in self._runs(set(names)).items() for r in runs if r.get("sid")}

    def _runs(self, task_ids: set[str]) -> dict[str, list[dict]]:
        """Сессии запусков: из метаданных Desktop (id задания в сессии) и запущенные через WebApp."""
        out: dict[str, list[dict]] = {}
        for tid, runs in self._webapp_runs().items():
            if tid in task_ids:
                out[tid] = [{"at": r["at"], "sid": r["sid"], "title": None, "status": "ok"}
                            for r in runs if isinstance(r, dict) and r.get("sid")]
        p = self.index_path()
        if not p:
            return out
        for f in p.parent.glob("local_*.json"):
            try:
                meta = json.loads(f.read_text("utf-8"))
            except (OSError, ValueError):
                continue
            tid = next((v for k, v in meta.items() if "cheduledTask" in k and isinstance(v, str) and v in task_ids), None)
            if tid:
                runs = out.setdefault(tid, [])
                sid = meta.get("cliSessionId")
                runs[:] = [r for r in runs if r["sid"] != sid]  # запуск из WebApp, который видит и Desktop
                runs.append({
                    "at": (meta.get("createdAt") or 0) / 1000, "sid": sid,
                    "title": meta.get("title"), "status": "ok",
                })
        for runs in out.values():
            runs.sort(key=lambda r: r["at"], reverse=True)
        return out

    def list(self) -> dict:
        index = self.index_path()
        tasks = self._read_index()["scheduledTasks"]
        runs = self._runs({t.get("id") for t in tasks})
        out = []
        for t in tasks:
            skill = read_skill(t.get("filePath", ""))
            sched = schedule_from_desktop(t)
            out.append({
                "id": t["id"], "name": t.get("displayName") or skill["description"] or t["id"],
                "prompt": skill["prompt"], "description": skill["description"], "missing_file": skill.get("missing", False),
                "cwd": t.get("cwd") or (t.get("userSelectedFolders") or [None])[0],
                "schedule": sched, "describe": describe(sched), "enabled": bool(t.get("enabled")),
                "model": t.get("model") or skill["model"], "mode": t.get("permissionMode") or "default",
                "account": t.get("webappAccount"),
                "next_run": next_run(t), "last_run": _parse_iso(t.get("lastRunAt")), "created": (t.get("createdAt") or 0) / 1000,
                "runs": runs.get(t["id"], [])[:30],
            })
        return {"tasks": out, "status": self.status, "found": bool(index), "desktop_running": None}

    # --- правки ---
    def _validate(self, data: dict) -> None:
        if data.get("mode") and data["mode"] not in PERMISSION_MODES:
            raise ValueError("Неизвестный режим разрешений")
        cwd = data.get("cwd")
        if cwd is not None and (not self.cfg.path_allowed(cwd) or not os.path.isdir(cwd)):
            raise ValueError("Папка проекта не существует или не разрешена")
        if data.get("schedule") is not None:
            schedule_to_desktop(data["schedule"])

    @staticmethod
    def _require_windows() -> None:
        # Desktop перезапускается через Планировщик и PowerShell; на macOS/Linux задания пока только читаются.
        if os.name != "nt":
            raise ValueError("Изменять задания Claude Desktop пока можно только на Windows. "
                             "На macOS и Linux используйте задания Codex или правьте их в самом Desktop.")

    def create(self, data: dict) -> str:
        self._require_windows()
        self._validate(data)
        prompt = str(data.get("prompt", "")).strip()
        if not prompt:
            raise ValueError("Пустой промпт")
        if not data.get("cwd"):
            raise ValueError("Выберите проект")
        name = str(data.get("name") or "").strip()[:120] or "Задание"
        existing = {t["id"] for t in self._read_index()["scheduledTasks"]} | {p.name for p in self.task_dir.glob("*")}
        base = slugify(name)
        task_id, n = base, 2
        while task_id in existing:
            task_id, n = f"{base}-{n}", n + 1
        model = None if data.get("model") in (None, "", "default") else data["model"]
        file_path = self.task_dir / task_id / "SKILL.md"
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(skill_text(task_id, name, prompt, model), "utf-8")
        entry = {"id": task_id, "displayName": name, "enabled": data.get("enabled", True), "filePath": str(file_path),
                 "createdAt": int(time.time() * 1000), "cwd": data["cwd"], "userSelectedFolders": [data["cwd"]],
                 **schedule_to_desktop(data["schedule"])}
        if model:
            entry["model"] = model
        if data.get("account"):
            entry["webappAccount"] = data["account"]
        if data.get("mode") and data["mode"] != "default":
            entry["permissionMode"] = data["mode"]

        def mutate(index: dict) -> None:
            index["scheduledTasks"] = [t for t in index["scheduledTasks"] if t.get("id") != task_id] + [entry]
        self._queue(mutate)
        return task_id

    def update(self, task_id: str, data: dict) -> None:
        self._require_windows()
        self._validate(data)
        cur = next((t for t in self._read_index()["scheduledTasks"] if t.get("id") == task_id), None)
        if cur is None:
            raise KeyError(task_id)
        skill = read_skill(cur.get("filePath", ""))
        name = str(data.get("name") or "").strip()[:120] if data.get("name") is not None else None
        model = data.get("model")
        model = (None if model in ("", "default") else model) if model is not None else (cur.get("model") or skill["model"])
        prompt = str(data["prompt"]).strip() if data.get("prompt") is not None else skill["prompt"]
        if not prompt:
            raise ValueError("Пустой промпт")
        # промпт и описание живут в SKILL.md — Desktop перечитывает его при каждом запуске
        path = Path(cur.get("filePath") or self.task_dir / task_id / "SKILL.md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(skill_text(task_id, name or cur.get("displayName") or skill["description"], prompt, model), "utf-8")

        patch: dict = {}
        if "account" in data and data["account"] != cur.get("webappAccount"):
            patch["webappAccount"] = data["account"]
        if name is not None and name != cur.get("displayName"):
            patch["displayName"] = name
        if data.get("enabled") is not None and bool(data["enabled"]) != bool(cur.get("enabled")):
            patch["enabled"] = bool(data["enabled"])
        if data.get("cwd") and data["cwd"] != cur.get("cwd"):
            patch["cwd"] = data["cwd"]
            patch["userSelectedFolders"] = [data["cwd"]]
        if model != cur.get("model"):
            patch["model"] = model
        mode = data.get("mode")
        if mode is not None and mode != (cur.get("permissionMode") or "default"):
            patch["permissionMode"] = None if mode == "default" else mode
        if data.get("schedule") is not None:
            new = schedule_to_desktop(data["schedule"])
            if new.get("cronExpression") != cur.get("cronExpression") or new.get("fireAt") != cur.get("fireAt"):
                patch["cronExpression"] = new.get("cronExpression")
                patch["fireAt"] = new.get("fireAt")
        if not patch:
            self.mgr.publish_all({"type": "jobs_changed"})
            return

        def mutate(index: dict) -> None:
            for t in index["scheduledTasks"]:
                if t.get("id") == task_id:
                    for k, v in patch.items():
                        if v is None:
                            t.pop(k, None)
                        else:
                            t[k] = v
        self._queue(mutate)

    def delete(self, task_id: str) -> None:
        self._require_windows()

        def mutate(index: dict) -> None:
            index["scheduledTasks"] = [t for t in index["scheduledTasks"] if t.get("id") != task_id]
            shutil.rmtree(self.task_dir / task_id, ignore_errors=True)
            runs = self._webapp_runs()
            if runs.pop(task_id, None) is not None:
                self._write_webapp_runs(runs)
        self._queue(mutate)

    def get(self, task_id: str) -> dict | None:
        return next((t for t in self.list()["tasks"] if t["id"] == task_id), None)

    # --- применение с перезапуском Desktop ---
    def _queue(self, fn: Callable[[dict], None]) -> None:
        self.pending.append(fn)
        self.status = {"state": "waiting", "error": None, "at": time.time(), "count": len(self.pending)}
        self.mgr.publish_all({"type": "jobs_changed"})
        if self._apply_task is None or self._apply_task.done():
            self._apply_task = asyncio.create_task(self._apply_soon())

    async def _apply_soon(self) -> None:
        await asyncio.sleep(DEBOUNCE)
        async with self._lock:
            batch, self.pending = self.pending, []
            if not batch:
                return
            self.status = {"state": "restarting", "error": None, "at": time.time(), "count": len(batch)}
            self.mgr.publish_all({"type": "jobs_changed"})
            try:
                await asyncio.to_thread(self._apply, batch)
                self.status = {"state": "idle", "error": None, "at": time.time()}
            except Exception as e:
                log.exception("Синхронизация с Desktop")
                self.status = {"state": "error", "error": str(e), "at": time.time()}
            self._mtime = self._index_mtime()
            self.mgr.publish_all({"type": "jobs_changed"})
            if self.pending:  # пока применяли — пришли ещё правки
                self._apply_task = asyncio.create_task(self._apply_soon())

    def _apply(self, batch: list[Callable[[dict], None]]) -> None:
        was_running = desktop_running()
        log.info("Desktop: применяю %d правок (Desktop %s)", len(batch), "запущен" if was_running else "закрыт")
        if was_running:
            stop_desktop()
            time.sleep(1.5)  # дать Desktop дописать файлы
        index = self._read_index()  # свежая версия: Desktop мог что-то сохранить при выходе
        for fn in batch:
            fn(index)
        self._write_index(index)
        started = time.time()
        start_desktop()
        self._wait_loaded(started)

    def _wait_loaded(self, since: float, timeout: float = 90) -> None:
        """Ждём в логе Desktop строку о загрузке заданий, записанную после перезапуска."""
        rx = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \[\w+\] \[CCDScheduledTasks\] Initialized", re.M)
        logf = LOCAL / "Claude" / "Logs" / "main.log"
        end = time.time() + timeout
        while time.time() < end:
            time.sleep(2)
            try:
                text = logf.read_text("utf-8", "ignore")[-400_000:]
            except OSError:
                continue
            for m in rx.finditer(text):
                if datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp() >= since - 2:
                    log.info("Desktop перезапущен и загрузил задания")
                    return
        raise RuntimeError("Desktop запущен, но не подтвердил загрузку заданий за 90 с — проверьте, открылся ли он")

    # --- слежение за изменениями из Desktop ---
    def _index_mtime(self) -> float:
        p = self.index_path()
        try:
            return p.stat().st_mtime if p else 0.0
        except OSError:
            return 0.0

    def start(self) -> None:
        if os.name == "nt":
            ensure_launch_task()
        self._mtime = self._index_mtime()
        self._watch_task = asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(5)
            m = await asyncio.to_thread(self._index_mtime)
            if m != self._mtime and self.status["state"] != "restarting":
                self._mtime = m
                self.mgr.publish_all({"type": "jobs_changed"})

    async def shutdown(self) -> None:
        for t in (self._watch_task, self._apply_task):
            if t:
                t.cancel()


def _parse_iso(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
