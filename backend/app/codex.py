"""Сессии OpenAI Codex CLI: каждое сообщение — запуск `codex exec --json` (продолжение — `exec resume`).

Чат хранится в data/codex/<sid>.json: папка, id треда Codex, название и элементы ленты
в том же формате, что и у Claude (text / thinking / tool / result / error / user).
Интерфейс CodexWorker совпадает с runner.Worker, поэтому WebSocket и UI работают без изменений.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import queue
import subprocess
import threading
import time
import tomllib
import uuid
from .codex_compact import compact_thread
from .codex_context import read_context, read_rate_limits
from .limit_waits import codex_limit
from . import addons, codex_history, orchestrator
from pathlib import Path
from typing import TYPE_CHECKING, Any
from .accounts import Account, NO_WINDOW, SYSTEM_DIR, cli_binary, kill_process, read_json, save_json
from .projects import extra_folders

if TYPE_CHECKING:
    from .runner import Manager

log = logging.getLogger(__name__)

CODEX_HOME = SYSTEM_DIR["codex"]
CODEX_MODES = ("plan", "acceptEdits", "bypassPermissions")


def capabilities(cwd: str, context: int | None = None, context_window: int | None = None,
                 account: Account | None = None, skill_cwds: list[str] | None = None) -> dict:
    from .skills import list_skills

    # Проектные скиллы ищем во всех папках проекта; пустой список — только личные (простой чат).
    folders = skill_cwds if skill_cwds is not None else [cwd]
    selected = {}
    for skill in list_skills(folders, "codex"):
        if skill["name"] not in selected or not skill.get("readOnly"):
            selected[skill["name"]] = skill
    commands = [{"name": s["name"], "description": s["description"], "argumentHint": "",
                 "builtin": False, "aliases": []} for s in selected.values()]
    try:
        result = subprocess.run(_codex_cmd(account) + ["mcp", "list", "--json"], cwd=cwd,
                                env=account.process_env() if account else None,
                                capture_output=True, text=True, encoding="utf-8", timeout=20,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Codex CLI недоступен или не ответил при чтении MCP") from exc
    if result.returncode:
        raise ValueError("Не удалось прочитать MCP Codex")
    mcp = []
    for server in json.loads(result.stdout):
        transport = server.get("transport") or {}
        mcp.append({"name": server["name"], "status": "configured" if server.get("enabled", True) else "disabled",
                    "error": None, "transport": transport.get("type", ""), "source": "config",
                    "scope": "Codex", "tools": 0})
    categories = ([{"id": "messages", "name": "Контекст Codex", "tokens": context, "kind": "used"}]
                  if context is not None else [])
    # роли субагентов: свои (~/.codex/agents, .codex/agents доверенного проекта, [agents.*]) и встроенные;
    # [agents] enabled = false в config.toml аккаунта выключает субагентов совсем
    from . import agent_defs

    try:
        agents_cfg = tomllib.loads(((account.home if account else CODEX_HOME) / "config.toml").read_text("utf-8")).get("agents")
    except (OSError, ValueError):
        agents_cfg = None
    supports_agents = not (isinstance(agents_cfg, dict) and agents_cfg.get("enabled") is False)
    if account is not None and account.kind == "managed":
        agent_defs.link_codex_homes([account.home])  # папка agents аккаунта — ссылка на ~/.codex/agents
    agents = agent_defs.session_roles(folders) if supports_agents else []
    return {"commands": commands, "agents": agents, "mcp": mcp,
            "context": {"categories": categories, "total": context, "max": context_window,
                        "percentage": round(context / context_window * 100) if context is not None and context_window else None},
            "output_style": None, "engine": "codex", "supports_compact": True,
            "supports_agents": supports_agents}


def codex_models(account: Account | None = None) -> list[dict]:
    """Модели из кеша Codex CLI — в формате ModelInfo фронтенда."""
    out = [{"value": "default", "displayName": "По умолчанию", "description": "Модель из настроек Codex",
            "supportedEffortLevels": ["low", "medium", "high", "xhigh"]}]
    home = account.home if account else CODEX_HOME
    try:
        cache = home / "models_cache.json"
        data = json.loads((cache if cache.is_file() else CODEX_HOME / cache.name).read_text("utf-8"))
        for m in data.get("models") or []:
            if m.get("visibility") != "list":
                continue
            out.append({"value": m["slug"], "displayName": m.get("display_name") or m["slug"],
                        "description": m.get("description") or "",
                        "supportedEffortLevels": [e.get("effort") for e in m.get("supported_reasoning_levels") or []]})
    except (OSError, ValueError, KeyError):
        pass
    try:
        config = tomllib.loads((home / "config.toml").read_text("utf-8"))
        default = next((m for m in out[1:] if m["value"] == config.get("model")), None)
        if default:
            out[0]["supportedEffortLevels"] = default["supportedEffortLevels"]
    except (OSError, ValueError):
        pass
    return out


class Store:
    """Чаты Codex на диске."""

    def __init__(self, data_dir: Path, account_for=None, *, native_allowed=None):
        self.dir = data_dir / "codex"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.account_for = account_for
        self.native_allowed = native_allowed
        self._native_sessions: dict[str, codex_history.NativeCodexSession] = {}
        self._native_checked = float("-inf")
        self._hidden_path = data_dir / "codex-hidden-threads.json"
        hidden = read_json(self._hidden_path, [])
        self._hidden_threads = {sid for sid in hidden if isinstance(sid, str)} if isinstance(hidden, list) else set()

    def path(self, sid: str) -> Path:
        return self.dir / f"{sid}.json"

    def exists(self, sid: str) -> bool:
        return self.path(sid).is_file() or self._native().get(sid) is not None

    def _native(self) -> dict[str, codex_history.NativeCodexSession]:
        if self.native_allowed is None:
            return {}
        with self._lock:
            if time.monotonic() - self._native_checked >= 15:
                self._native_sessions = {s.id: s for s in codex_history.scan(CODEX_HOME, self.native_allowed)
                                         if s.id not in self._hidden_threads}
                self._native_checked = time.monotonic()
            return self._native_sessions

    def get(self, sid: str) -> dict | None:
        try:
            data = json.loads(self.path(sid).read_text("utf-8"))
        except FileNotFoundError:
            session = self._native().get(sid)
            if session is None:
                return None
            data = session.read()
        except (OSError, ValueError):
            return None
        account = self.account_for(sid) if self.account_for else None
        data.update(read_context(account.home if account else CODEX_HOME, data))
        return data

    def save(self, data: dict) -> None:
        data["updated"] = int(time.time() * 1000)
        with self._lock:
            tmp = self.path(data["id"]).with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
            tmp.replace(self.path(data["id"]))

    def create(self, sid: str, cwd: str) -> dict:
        data = {"id": sid, "cwd": cwd, "thread": None, "title": None, "created": int(time.time() * 1000), "items": []}
        self.save(data)
        return data

    def delete(self, sid: str) -> None:
        path = self.path(sid)
        thread = (read_json(path, {}) or {}).get("thread") or sid
        with self._lock:
            if self.native_allowed is not None and thread not in self._hidden_threads:
                hidden = self._hidden_threads | {thread}
                save_json(self._hidden_path, sorted(hidden))
                self._hidden_threads = hidden
                self._native_sessions.pop(thread, None)
            path.unlink(missing_ok=True)

    def list(self) -> list[dict]:
        out = []
        for p in self.dir.glob("*.json"):
            try:
                d = json.loads(p.read_text("utf-8"))
            except (OSError, ValueError):
                continue
            first = next((i.get("text") for i in d.get("items", []) if i.get("kind") == "user"), None)
            out.append({"id": d["id"], "cwd": d.get("cwd"), "title": d.get("title") or (first or "")[:120] or "Без названия",
                        "updated": d.get("updated"), "created": d.get("created"), "empty": not d.get("items"),
                        "job_id": d.get("job_id"), "thread": d.get("thread")})
        known = {value for row in out for value in (row["id"], row["thread"])}
        out.extend({**s.summary(), "empty": False} for sid, s in self._native().copy().items() if sid not in known)
        return out


# Сколько ждать, пока потоки чтения дочитают уже записанный вывод после выхода codex exec.
_PIPE_DRAIN_SECONDS = 3.0


def _pump(proc: subprocess.Popen, on_line) -> tuple[int, str]:
    """Передаёт строки stdout в on_line до выхода процесса; возвращает (код выхода, stderr).

    Конец хода определяется выходом процесса, а не EOF пайпов. Фоновые процессы, которые
    запустил Codex (dev-сервер через Start-Process с перенаправлением вывода и т. п.), наследуют
    копии наших пайпов и держат их открытыми, пока живут: EOF может не прийти никогда.
    """
    err: list[bytes] = []

    def read_out() -> None:
        try:
            for raw in proc.stdout:  # type: ignore[union-attr]
                on_line(raw.decode("utf-8", "replace"))
        except (OSError, ValueError):
            pass
        finally:
            proc.stdout.close()  # type: ignore[union-attr]

    def read_err() -> None:
        try:
            while chunk := proc.stderr.read1(65536):  # type: ignore[union-attr]
                err.append(chunk)
        except (OSError, ValueError):
            pass
        finally:
            proc.stderr.close()  # type: ignore[union-attr]

    readers = [threading.Thread(target=f, daemon=True, name=f"codex-{f.__name__}:{proc.pid}")
               for f in (read_out, read_err)]
    for t in readers:
        t.start()
    code = proc.wait()
    deadline = time.monotonic() + _PIPE_DRAIN_SECONDS
    for t in readers:
        t.join(max(0, deadline - time.monotonic()))
    if any(t.is_alive() for t in readers):
        # Потоки завершатся сами, когда фоновый процесс закроет унаследованные дескрипторы.
        log.info("codex exec %s завершился, но его пайпы держит фоновый процесс; ход закрыт по выходу", proc.pid)
    return code, b"".join(list(err)).decode("utf-8", "replace")


def _codex_cmd(account: Account | None = None) -> list[str]:
    return account.command() if account else [cli_binary("codex")]


def is_team_worker(mgr, sid: str) -> bool:
    team = getattr(mgr, "team", None)
    return bool(team and team.is_worker(sid))


def orchestrator_settings(mgr, sid: str) -> dict | None:
    """Настройки режима оркестратора этой сессии; у исполнителя и в нетронутом чате — None."""
    prefs = getattr(mgr, "prefs", None)
    if prefs is None or is_team_worker(mgr, sid):
        return None
    return prefs.get(sid).get("orchestrator")


def webapp_mcp_args(mgr, sid: str) -> list[str]:
    worker = is_team_worker(mgr, sid)
    lead = orchestrator.active(orchestrator_settings(mgr, sid))
    bridges = [
        ("browser", "webapp_browser", ("browser",), 1900),
        ("delegation", "webapp_delegation", ("list_workers", "delegate"), 260),
        ("chat_files", "webapp_chat", ("send_files",), 120),
        ("chat_history", "webapp_chats", ("chats",), 60),
    ]
    if worker:
        bridges = bridges[:1]  # исполнителю из мостов OMNEX нужен только браузер
    elif lead:
        bridges[1] = ("team", "webapp_team", ("assign", "wait"), 1900)
    # Встроенные субагенты Codex работают на модели ведущего, а исполнитель не делегирует дальше.
    args = ["-c", "agents.enabled=false"] if worker or lead else []
    for service, name, tools, timeout in bridges:
        bridge = getattr(mgr, service, None)
        if bridge is not None:
            args += mcp_cli_args(name, bridge.mcp_config(sid), tools, timeout)
    return args


def mcp_cli_args(name: str, config: dict, tools: tuple[str, ...], timeout: int) -> list[str]:
    prefix = f"mcp_servers.{name}"
    args = ["-c", f"{prefix}.tool_timeout_sec={timeout}"]
    for tool in tools:
        args += ["-c", f'{prefix}.tools.{tool}.approval_mode="approve"']
    for key in ("command", "args", "env"):
        value = config[key]
        # TOML inline tables use '=' rather than JSON's ':'.
        encoded = ("{" + ", ".join(f"{json.dumps(k)} = {json.dumps(v, ensure_ascii=False)}" for k, v in value.items()) + "}"
                   if isinstance(value, dict) else json.dumps(value, ensure_ascii=False))
        args += ["-c", f"{prefix}.{key}={encoded}"]
    return args


def _read_account(account: Account | None, *, usage: bool) -> tuple[dict, dict]:
    proc = subprocess.Popen(_codex_cmd(account) + ["app-server", "--stdio"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=account.process_env() if account else None, creationflags=NO_WINDOW)
    replies: queue.Queue = queue.Queue()

    def read() -> None:
        try:
            for line in proc.stdout:
                try:
                    replies.put(json.loads(line))
                except ValueError:
                    continue
        finally:
            replies.put(None)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    deadline = time.monotonic() + 25

    def request(rid: int, method: str, params: dict) -> dict:
        proc.stdin.write((json.dumps({"id": rid, "method": method, "params": params}) + "\n").encode())
        proc.stdin.flush()
        while True:
            try:
                reply = replies.get(timeout=max(0, deadline - time.monotonic()))
            except queue.Empty:
                raise TimeoutError("Codex usage request timed out") from None
            if reply is None:
                raise RuntimeError("Codex app-server closed before returning usage")
            if reply.get("id") == rid:
                if "error" in reply:
                    raise RuntimeError("Codex usage request failed")
                return reply.get("result") or {}

    try:
        request(1, "initialize", {"clientInfo": {"name": "claude_web", "version": "1.0"}})
        proc.stdin.write(b'{"method":"initialized"}\n')
        proc.stdin.flush()
        info = request(2, "account/read", {"refreshToken": False}).get("account") or {}
        return info, request(3, "account/rateLimits/read", {}) if usage and info.get("type") == "chatgpt" else {}
    finally:
        if proc.poll() is None:
            kill_process(proc.pid)
        proc.wait(timeout=5)
        reader.join(timeout=5)
        proc.stdin.close()
        proc.stdout.close()


def read_codex_account(account: Account) -> dict:
    return _read_account(account, usage=False)[0]


def _read_subscription_limits(account: Account | None = None) -> dict | None:
    """Read usage from the same CLI login used by `codex exec`, without starting a turn."""
    info, data = _read_account(account, usage=True)
    snapshot = (data.get("rateLimitsByLimitId") or {}).get("codex") or data.get("rateLimits") or {}
    windows = {}
    for key, fallback in (("primary", "Основной лимит"), ("secondary", "Дополнительный лимит")):
        window = snapshot.get(key) or {}
        if window.get("usedPercent") is None:
            continue
        minutes = window.get("windowDurationMins")
        name = "Неделя" if minutes == 10080 else (
            f"{minutes // 60} ч" if minutes and minutes % 60 == 0 else f"{minutes} мин" if minutes else fallback)
        windows[key] = {"utilization": window["usedPercent"] / 100, "resetsAt": window.get("resetsAt"), "name": name}
    return {"windows": windows, "updated": time.time(), "account": info.get("email")} if windows else None


class SubscriptionLimits:

    def __init__(self):
        self.locks: dict[str, asyncio.Lock] = {}
        self.values: dict[str, tuple[float, dict | None]] = {}

    async def get(self, account: Account | None = None) -> dict | None:
        key = account.id if account else "x_system"
        async with self.locks.setdefault(key, asyncio.Lock()):
            checked, value = self.values.get(key, (float("-inf"), None))
            if time.monotonic() - checked >= 60:
                try:
                    value = await asyncio.to_thread(_read_subscription_limits, account)
                except Exception:
                    log.warning("Не удалось получить лимиты подписки Codex для %s", key)
                    value = None
                self.values[key] = (time.monotonic(), value)
            return value

    def invalidate(self, account_id: str = "x_system") -> None:
        self.values.pop(account_id, None)


def _tool_item(it: dict) -> dict | None:
    """Элемент Codex → карточка инструмента в стиле Claude."""
    t, iid = it.get("type"), it.get("id")
    if t == "command_execution":
        done = it.get("status") not in (None, "in_progress")
        res = {"text": it.get("aggregated_output") or "", "is_error": (it.get("exit_code") or 0) != 0} if done else None
        return {"kind": "tool", "name": "Shell", "input": {"command": it.get("command", "")}, "result": res}
    if t == "file_change":
        changes = it.get("changes") or []
        text = "\n".join(f"{c.get('kind', '')} {c.get('path', '')}" for c in changes)
        res = {"text": text, "is_error": it.get("status") == "failed"} if it.get("status") != "in_progress" else None
        return {"kind": "tool", "name": "Изменение файлов",
                "input": {"file_path": changes[0].get("path") if len(changes) == 1 else f"{len(changes)} файлов",
                          "changes": changes}, "result": res}
    if t == "mcp_tool_call":
        res = None
        if it.get("status") not in (None, "in_progress"):
            r = it.get("result") or {}
            text = "\n".join(c.get("text", "") for c in (r.get("content") or []) if isinstance(c, dict)) if isinstance(r, dict) else str(r)
            err = it.get("error")
            res = {"text": (err.get("message") if isinstance(err, dict) else None) or text, "is_error": bool(err)}
        return {"kind": "tool", "name": f"mcp__{it.get('server')}__{it.get('tool')}", "input": it.get("arguments") or {}, "result": res}
    if t == "web_search":
        return {"kind": "tool", "name": "WebSearch", "input": {"query": it.get("query", "")}, "result": {"text": "", "is_error": False}}
    if t == "todo_list":
        todos = [{"content": x.get("text", ""), "status": "completed" if x.get("completed") else "pending"} for x in it.get("items") or []]
        return {"kind": "tool", "name": "TodoWrite", "input": {"todos": todos}, "result": {"text": "", "is_error": False}}
    return None


def job_parts(job: tuple) -> tuple[str | None, list[dict], str | None]:
    """(text, images, item_id) из сообщения очереди; сообщения старого формата без id тоже читаются."""
    if len(job) == 2:
        return job[0], job[1], None
    return job


def cancel_worker_queue(worker) -> None:
    """Снять сообщения из очереди воркера, пометив их отменёнными в ленте."""
    entries = []
    while not worker.queue.empty():
        entries.append(worker.queue.get_nowait())
    index = getattr(worker, "index", {})
    patch_item = getattr(worker, "_patch", None)
    for entry in entries:
        item_id = None if entry is None else job_parts(entry)[2]
        item = index.get(item_id) if item_id else None
        if item is not None and not item.get("cancelled"):
            if patch_item:
                patch_item(item_id, queued=False, cancelled=True)
            else:
                item.update(queued=False, cancelled=True)
    save = getattr(worker, "_save", None)
    if save:
        save()


async def interrupt_worker(worker, *, finish_browser: bool = True) -> None:
    """Прервать текущий ход Codex, не очищая очередь."""
    if not worker.busy:
        return
    if finish_browser and getattr(getattr(worker, "mgr", None), "browser", None):
        worker.mgr.browser.finish(worker.sid)
    proc = getattr(worker, "proc", None)
    if proc and proc.poll() is None:
        worker.stopped = True
        # codex.cmd/codex (node) → codex: гасим всё дерево процессов
        kill_process(proc.pid)
        add = getattr(worker, "_add", None)
        if add:
            add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": "Остановлено пользователем"})


class CodexWorker:
    def __init__(self, mgr: Manager, sid: str, data: dict):
        self.mgr, self.sid, self.data = mgr, sid, data
        self.cwd = data["cwd"]
        self.base: list[dict] = data["items"]
        self.items = self.base  # одна лента: всё сразу пишется в файл
        for item in self.items:
            item.pop("queued", None)  # после перезапуска очередь не сохраняется
        self.index: dict[str, dict] = {i["id"]: i for i in self.items if "id" in i}
        self.seq = 0
        self.queue: asyncio.Queue = asyncio.Queue()
        self.busy = False
        self.closing = False
        self.client = None
        self.proc: subprocess.Popen | None = None
        self.model: str | None = None
        self.context: int | None = data.get("context")
        self.context_window: int | None = data.get("context_window")
        self.context_usage: dict | None = data.get("context_usage")
        self.context_model: str | None = data.get("context_model")
        self.started_turn = 0.0
        self.stopped = False
        self.compacting = False
        self.account = mgr.account_for(sid, "codex")
        from .codex_agents import Tracker
        self.tracker = Tracker(self)  # субагенты хода — по rollout-файлам
        self.task = asyncio.create_task(self._main(), name=f"codex:{sid}")

    # --- события (как в runner.Worker) ---
    def _emit(self, ev: dict) -> None:
        self.seq += 1
        self.mgr.publish(self.sid, {"type": "event", "sid": self.sid, "seq": self.seq, "ev": ev})

    def _add(self, item: dict) -> dict:
        self.items.append(item)
        self.index[item["id"]] = item
        self._emit({"op": "add", "item": item})
        return item

    def _patch(self, item_id: str, **fields: Any) -> None:
        item = self.index.get(item_id)
        if item is None:
            return
        item.update(fields)
        self._emit({"op": "patch", "id": item_id, "set": fields})

    def state(self) -> dict:
        return {"running": self.busy, "queued": self.queue.qsize(), "model": self.model,
                "started": self.started_turn if self.busy else None, "context": self.context,
                "compacting": self.compacting, "context_window": self.context_window,
                "context_usage": self.context_usage, "context_model": self.context_model}

    def _refresh_context(self) -> None:
        state = read_context(self.account.home, self.data)
        self.rate_limits = read_rate_limits(self.account.home, self.data)
        self.context = state["context"]
        self.context_window = state["context_window"]
        self.context_usage = state["context_usage"]
        self.context_model = state["context_model"]

    def _sample_quota(self) -> None:
        activity = getattr(self.mgr, "activity", None)
        if activity is not None:
            activity.quota_sample(self.sid, getattr(self, "rate_limits", None))

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        if not busy and getattr(self.mgr, "browser", None):
            self.mgr.browser.finish(self.sid)
        if busy:
            self.started_turn = time.time()
        self._emit({"op": "state", **self.state()})
        self.mgr.publish_all({"type": "status", "sid": self.sid, "running": busy})

    def snapshot(self) -> dict:
        return {"type": "snapshot", "sid": self.sid, "cwd": self.cwd, "items": list(self.items), "engine": "codex",
                "seq": self.seq, "state": self.state(), "prefs": self.mgr.prefs.get(self.sid)}

    def _save(self) -> bool:
        self.data["context"] = self.context
        self.data.update(context_version=1, context_window=self.context_window,
                         context_usage=self.context_usage, context_model=self.context_model)
        try:
            self.mgr.codex.save(self.data)
            return True
        except OSError:
            log.exception("Не удалось сохранить чат Codex %s", self.sid)
            return False

    # --- цикл ---
    async def _main(self) -> None:
        try:
            while True:
                try:
                    job = await asyncio.wait_for(self.queue.get(), timeout=self.mgr.cfg.idle_timeout)
                except asyncio.TimeoutError:
                    registry = getattr(self.mgr, "agents", None)
                    if registry is not None and registry.active(self.sid):
                        continue  # фоновые субагенты ещё работают — процесс Codex не закрываем
                    job = None
                if job is None:
                    self.closing = True
                    if self.queue.empty():
                        break
                    self.closing = False
                    continue
                text, images, item_id = job_parts(job)
                self._clear_queued(item_id)
                self._set_busy(True)
                try:
                    self.account = self.mgr.account_for(self.sid, "codex")
                    await asyncio.to_thread(self.mgr.accounts.prepare, self.account)
                    if text is None:
                        await self._compact()
                    else:
                        await self._turn(text, images)
                except Exception as e:
                    log.exception("Codex %s: ошибка хода", self.sid)
                    self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": f"{type(e).__name__}: {e}"})
                finally:
                    self.compacting = False
                    self.mgr.codex_limits.invalidate(self.account.id)
                    self.mgr.publish_all({"type": "limits", "engine": "codex", "id": self.account.id})
                    for it in self.items:
                        if it.get("streaming"):
                            self._patch(it["id"], streaming=False)
                    self._save()
                    self._set_busy(False)
        finally:
            self.closing = True
            if self.busy:
                self._set_busy(False)
            self.mgr.worker_done(self)

    def _args(self, image_paths: list[str]) -> list[str]:
        prefs = self.mgr.prefs.get(self.sid)
        account = getattr(self, "account", None)
        args = _codex_cmd(account) + ["exec", "--json", "--skip-git-repo-check", "-C", self.cwd]
        if prefs["mode"] == "plan":
            args += ["--sandbox", "read-only"]
        elif prefs["mode"] in ("default", "acceptEdits"):
            args += ["--sandbox", "workspace-write"]
            # остальные папки проекта доступны на запись наравне с рабочей
            get_folders = getattr(self.mgr, "session_folders", None)
            for folder in extra_folders(get_folders(self.sid) if get_folders else (), self.cwd):
                args += ["--add-dir", folder]
        else:
            # в exec-режиме Codex не может спросить разрешение — даём полный доступ, как «Без вопросов»
            args += ["--dangerously-bypass-approvals-and-sandbox"]
        args += ["-c", 'approval_policy="never"']
        args += webapp_mcp_args(self.mgr, self.sid) + addons.codex_mcp()[0]
        model = prefs["model"]
        if model and model != "default":
            args += ["-m", model]
        config = {}
        try:
            config = tomllib.loads(((account.home if account else CODEX_HOME) / "config.toml").read_text("utf-8"))
        except (OSError, ValueError):
            pass
        if not model and config.get("model"):
            args += ["-m", config["model"]]
        effort = prefs["effort"] or config.get("model_reasoning_effort") or "medium"
        args += ["-c", f'model_reasoning_effort="{effort}"']
        for p in image_paths:
            args.append(f"--image={p}")
        if self.data.get("thread"):
            args += ["resume", self.data["thread"], "-"]
        else:
            args += ["-"]
        return args

    async def _turn(self, text: str, images: list[dict]) -> None:
        paths = []
        up = self.mgr.cfg.data_dir / "uploads"
        up.mkdir(parents=True, exist_ok=True)
        for im in images:
            ext = (im.get("media_type") or "image/png").split("/")[-1].replace("jpeg", "jpg")
            p = up / f"codex-{uuid.uuid4().hex[:10]}.{ext}"
            p.write_bytes(base64.b64decode(im["data"]))
            paths.append(str(p))
        self.stopped = False
        self.turn_id = uuid.uuid4().hex[:12]  # id элементов Codex (item_0…) повторяются в каждом ходе
        args = self._args(paths)
        env = {**self.account.process_env(), **addons.codex_mcp()[1]}
        loop = asyncio.get_running_loop()
        lines: asyncio.Queue = asyncio.Queue()
        processes = getattr(self.mgr, "processes", None)

        def run() -> int | None:
            code, stderr, proc = None, "", None
            try:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                self.proc = proc = subprocess.Popen(args, cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                    stderr=subprocess.PIPE, env=env, creationflags=flags)
                if processes:
                    processes.add(proc.pid, self.sid)
                assert proc.stdin and proc.stdout and proc.stderr
                proc.stdin.write(text.encode("utf-8"))
                proc.stdin.close()
                code, stderr = _pump(proc, lambda raw: loop.call_soon_threadsafe(lines.put_nowait, raw))
                return code
            finally:
                if processes and proc:
                    processes.release(proc.pid)
                # Даже если запуск упал: без __end__ цикл ниже ждал бы вечно.
                loop.call_soon_threadsafe(lines.put_nowait, ("__end__", code, stderr))

        fut = asyncio.ensure_future(asyncio.to_thread(run))
        context_checked = 0.0
        while True:
            try:
                # Пока основной агент ждёт субагентов, exec молчит — rollout всё равно проверяем раз в 2 с.
                line = await asyncio.wait_for(lines.get(), 2)
            except asyncio.TimeoutError:
                line = None
            if isinstance(line, tuple):
                _, code, stderr = line
                if code and not self.stopped:  # code=None: запуск не удался, исключение придёт из fut
                    tail = "\n".join(l for l in stderr.strip().splitlines()[-15:] if "Reading additional input" not in l)
                    self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}",
                               "text": f"Codex завершился с кодом {code}" + (f":\n{tail}" if tail else "")})
                break
            line = line.strip() if line else ""
            if line.startswith("{"):
                try:
                    self._handle(json.loads(line))
                except ValueError:
                    pass
            if self.data.get("thread") and time.monotonic() - context_checked >= 2:
                await asyncio.to_thread(self._refresh_context)
                await self.tracker.apoll()
                self._sample_quota()
                self._emit({"op": "state", **self.state()})
                context_checked = time.monotonic()
        await fut
        self.proc = None
        await asyncio.to_thread(self.tracker.finish, self.stopped)
        await asyncio.to_thread(self._refresh_context)
        self._sample_quota()
        self._emit({"op": "state", **self.state()})

    def _handle(self, ev: dict) -> bool:
        t = ev.get("type")
        if t == "thread.started":
            self.data["thread"] = ev.get("thread_id")
            self._save()
        elif t in ("item.started", "item.updated", "item.completed"):
            it = ev.get("item") or {}
            kind = it.get("type")
            iid = f"cx:{self.turn_id}:{it.get('id')}"
            if kind in ("agent_message", "reasoning"):
                k = "text" if kind == "agent_message" else "thinking"
                txt = it.get("text") or ""
                if iid in self.index:
                    self._patch(iid, text=txt, streaming=t != "item.completed")
                elif txt.strip():
                    self._add({"kind": k, "id": iid, "text": txt, "streaming": t != "item.completed"})
            elif kind == "error":
                self._add({"kind": "error", "id": iid, "text": it.get("message", "Ошибка")})
            else:
                tool = _tool_item(it)
                if tool:
                    if iid in self.index:
                        self._patch(iid, input=tool["input"], result=tool["result"], streaming=t != "item.completed")
                    else:
                        self._add({**tool, "id": iid, "streaming": t != "item.completed"})
        elif t == "turn.completed":
            usage = ev.get("usage") or {}
            # exec reports cumulative session spend here, not the active context.
            self._add({"kind": "result", "id": f"res:{uuid.uuid4().hex}",
                       "duration_ms": int((time.time() - self.started_turn) * 1000), "num_turns": 1,
                       "is_error": False, "subtype": "success", "errors": None,
                       "usage": {"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                                 "cache_read_input_tokens": usage.get("cached_input_tokens")}})
            self._emit({"op": "state", **self.state()})
            return True
        elif t == "turn.failed":
            self._add_error((ev.get("error") or {}).get("message") or "Ход не удался")
            return True
        elif t == "error":
            self._add_error(ev.get("message"))
        return False

    def _add_error(self, message: str | None) -> None:
        """Ошибка от Codex. Исчерпанный лимит подписки помечается: после сброса агент продолжит сам."""
        limit = codex_limit(message or "", getattr(self, "rate_limits", None), self.account.id)
        self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": f"Codex: {message}",
                   **({"limit": limit} if limit else {})})

    async def _compact(self) -> None:
        self._add({"kind": "note", "id": f"note:{uuid.uuid4().hex}", "text": "Сжимаю контекст Codex…"})
        self.stopped = False
        await asyncio.to_thread(compact_thread, _codex_cmd(self.account), self.data["thread"], self.cwd,
                                self.mgr.prefs.get(self.sid), lambda proc: setattr(self, "proc", proc),
                                env=self.account.process_env())
        self.context = None  # The next turn supplies the actual size after compaction.
        self.context_usage = None
        self._add({"kind": "note", "id": f"note:{uuid.uuid4().hex}",
                   "text": "Контекст Codex сжат. Размер обновится после следующего ответа."})

    def compact(self) -> None:
        if self.busy or self.compacting or not self.queue.empty():
            raise ValueError("Дождитесь окончания ответа")
        if not self.data.get("thread"):
            raise ValueError("Сначала отправьте сообщение в этот чат")
        self.compacting = True
        self.queue.put_nowait((None, [], None))

    # --- управление ---
    def _take_entries(self) -> list:
        entries = []
        while not self.queue.empty():
            entries.append(self.queue.get_nowait())
        return entries

    def _put_entries(self, entries: list) -> None:
        for entry in entries:
            self.queue.put_nowait(entry)

    @staticmethod
    def _entry_item_id(entry) -> str | None:
        return None if entry is None else job_parts(entry)[2]

    def _clear_queued(self, item_id: str | None) -> None:
        if item_id and (item := self.index.get(item_id)) and item.get("queued"):
            self._patch(item_id, queued=False)

    def _cancel_queue(self) -> None:
        cancel_worker_queue(self)

    def cancel_queued(self, item_id: str) -> bool:
        entries = self._take_entries()
        target = next((e for e in entries if self._entry_item_id(e) == item_id), None)
        if target is None:
            self._put_entries(entries)
            return False
        self._put_entries([e for e in entries if e is not target])
        self._patch(item_id, queued=False, cancelled=True)
        self._save()
        self._emit({"op": "state", **self.state()})
        return True

    async def send_queued_now(self, item_id: str) -> bool:
        entries = self._take_entries()
        pos = next((i for i, e in enumerate(entries) if self._entry_item_id(e) == item_id), None)
        if pos is None:
            self._put_entries(entries)
            return False
        selected = entries[pos]
        rest = entries[:pos] + entries[pos + 1:]
        rest.insert(0, selected)
        self._put_entries(rest)
        self._emit({"op": "state", **self.state()})
        await self.interrupt()
        return True

    async def interrupt(self) -> None:
        """Прервать текущий ход, сохранив очередь."""
        await interrupt_worker(self)

    def send(self, text: str, images: list[dict], *, skill_mentions: list[str] | None = None) -> None:
        media = [f"data:{im['media_type']};base64,{im['data']}" for im in images]
        queued = self.busy or self.compacting or not self.queue.empty()
        item = {"kind": "user", "id": f"u:{uuid.uuid4().hex}", "text": text, "images": len(images), "media": media,
                **({"queued": True} if queued else {})}
        if skill_mentions:
            item["skillMentions"] = skill_mentions
        self._add(item)
        if not self.data.get("title"):
            self.data["title"] = text.strip().splitlines()[0][:120] if text.strip() else None
        self._save()
        self.queue.put_nowait((text, images, item["id"]))
        if self.busy or queued:
            self._emit({"op": "state", **self.state()})

    def resume(self, prompt: str, note: str) -> None:
        """Служебный ход, как у Worker: в чате видна только заметка."""
        self._add({"kind": "note", "id": f"note:{uuid.uuid4().hex}", "text": note})
        self._save()
        self.queue.put_nowait((prompt, [], None))

    async def stop(self) -> None:
        if getattr(self.mgr, "browser", None):
            self.mgr.browser.finish(self.sid)
        cancel_worker_queue(self)
        if not self.busy:
            self.compacting = False
        emit = getattr(self, "_emit", None)
        if emit:
            emit({"op": "state", **self.state()})
        await interrupt_worker(self, finish_browser=False)

    async def apply_prefs(self, model: str | None, mode: str | None, effort_changed: bool = False) -> None:
        return None  # настройки читаются при каждом запуске codex exec

    def resolve(self, token: str, choice: str, message: str | None, updated_input: dict | None) -> bool:
        return False
