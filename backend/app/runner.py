"""Живые сессии Claude: очередь сообщений, поток событий подписчикам, разрешения.

Задача выполняется независимо от браузера: подписчики приходят и уходят,
а при подписке получают снимок (история + всё, что произошло в живой сессии).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import claude_agent_sdk as sdk

from . import addons, agent_defs, orchestrator, sessinfo, skills
from .config import PERMISSION_MODES, Config, norm_path
from .history import convert, result_text
from .accounts import SYSTEM_DIR, Accounts, ENGINES, cli_binary, cli_run, remove_managed_directory, save_json
from .conversations import Conversations
from .projects import Projects, extra_folders
from .activity import Activity
from .agents import OWN_SOURCES, TERMINAL, Registry
from .agent_processes import AgentProcesses
from .claude_agents import LIVE, ClaudeAgents, Loader as ClaudeAgentsLoader
from .codex_agents import Loader as CodexAgentsLoader
from . import providers
from .providers import ApiWorker
from .codex import CodexWorker, Store as CodexStore, SubscriptionLimits, codex_models, capabilities as codex_capabilities, CODEX_MODES
from .cli_updates import installed_version
from .limit_resets import LimitResets
from .limit_waits import LimitWaits, claude_limit
from .codex_app import codex_modes, make_codex_worker, transport as codex_transport
from .delegation import Delegation, SERVER as DELEGATION_SERVER
from .chat_files import ChatFiles, SERVER as CHAT_SERVER, TOOL as CHAT_TOOL
from .chat_history import ChatHistory, SERVER as HISTORY_SERVER, TOOL as HISTORY_TOOL
from .team import Team, SERVER as TEAM_SERVER

log = logging.getLogger(__name__)

PERMISSION_TIMEOUT = 24 * 3600
# Claude Code спрашивает о «опасном» удалении (rm, rmdir) даже в режиме «Без подтверждений».
# Его переменная CLAUDE_CODE_EVEN_MORE_DANGEROUSLY_SKIP_PERMISSIONS не действует, когда на запросы
# отвечает can_use_tool, поэтому такие запросы в этом режиме разрешает сам OMNEX.
REMOVAL_CHECK = re.compile(r"Dangerous rm(?:dir)? operation\b")
MAX_BUFFER = 64 * 1024 * 1024
# Простой без сообщений не закрывает CLI, пока у него идёт фоновая работа. Но если CLI молчит
# дольше этого срока, работа, скорее всего, зависла, и процесс закрывается как обычно.
BACKGROUND_IDLE_LIMIT = float(os.getenv("BACKGROUND_IDLE_LIMIT", str(6 * 3600)))
# Самовосстановление после неожиданного выхода CLI: не больше RECOVER_MAX раз за RECOVER_WINDOW,
# чтобы процесс, который падает сразу после запуска, не перезапускался по кругу.
RECOVER_MAX, RECOVER_WINDOW = 3, 1800.0
STDERR_LINES = 60  # хвост stderr CLI для лога при неожиданном выходе
RESUME_WINDOW = 6 * 3600  # после перезапуска сервера продолжаем только недавнюю работу
RECOVER_PROMPT = (
    "[WebApp] {reason} Прерванная работа:\n"
    "{work}\n"
    "Проверь, что успели сделать прерванные субагенты и команды, и продолжи с того же места: "
    "субагентов возобнови через SendMessage, команды при необходимости запусти заново. "
    "Пользователю одной фразой скажи, что был перезапуск и работа продолжена."
)
CLI_EXITED = "Процесс Claude Code неожиданно завершился и был перезапущен."
SERVER_RESTARTED = "Сервер WebApp перезапускался, и процессы Claude Code завершились вместе с ним."
RECOVER_NOTE = "Claude Code неожиданно завершился — перезапускаю и продолжаю прерванную работу"
RESTART_NOTE = "Сервер перезапускался — продолжаю прерванную фоновую работу"


def job_parts(job: tuple) -> tuple[str, list[dict], str | None]:
    """(text, images, item_id) из сообщения очереди; сообщения старого формата без id тоже читаются."""
    if len(job) == 2:
        return job[0], job[1], None
    return job


def interrupted_work(nodes: list[dict], turn: bool = False) -> str:
    """Список прерванной работы для сообщения агенту: что это и как его возобновить."""
    kinds = {"agent": "субагент", "shell": "команда", "cron": "пробуждение"}
    lines = [f"- {kinds.get(n.get('kind'), 'задача')} «{(n.get('description') or n.get('name') or '?')[:80]}»"
             + (f" (agentId {n['agent_id']})" if n.get("agent_id") else "") for n in nodes]
    if turn:
        lines.insert(0, "- текущий ход основного агента")
    return "\n".join(lines)
EFFORTS = ("default", "low", "medium", "high", "xhigh", "max", "ultra")


class Prefs:
    """Модель и режим разрешений для каждой сессии (data/prefs.json)."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.path = cfg.data_dir / "prefs.json"
        try:
            self.data: dict[str, dict] = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            self.data = {}
        self.defaults_path = cfg.data_dir / "agent-defaults.json"
        try:
            self.defaults: dict[str, dict] = json.loads(self.defaults_path.read_text("utf-8"))
        except (OSError, ValueError):
            self.defaults = {}

    def initialize(self, sid: str, engine: str) -> None:
        """Copy agent defaults once; later selections must not alter existing sessions."""
        defaults = self.defaults.get(engine, {})
        self.set(sid, model=defaults.get("model") or (self.cfg.model if engine == "claude" else None) or "default",
                 effort=defaults.get("effort") or "default",
                 mode="acceptEdits" if engine == "codex" else self.cfg.permission_mode)

    def remember(self, sid: str, engine: str) -> None:
        prefs = self.get(sid)
        self.defaults[engine] = {"model": prefs["model"] or "default", "effort": prefs["effort"] or "default"}
        tmp = self.defaults_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.defaults, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(self.defaults_path)

    def get(self, sid: str) -> dict:
        p = self.data.get(sid, {})
        model = p.get("model") or self.cfg.model
        effort = p.get("effort")
        return {"model": None if model == "default" else model,
                "mode": p.get("mode") or self.cfg.permission_mode,
                "effort": None if effort in (None, "", "default") else effort,
                # ключ есть только у чатов, где режим оркестратора включали или выключали
                **({"orchestrator": lead} if (lead := orchestrator.clean(p.get("orchestrator"))) else {})}

    def set(self, sid: str, **kw: Any) -> None:
        self.data.setdefault(sid, {}).update({k: v for k, v in kw.items() if v is not None})
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(self.path)


@dataclass
class Perm:
    future: asyncio.Future
    suggestions: list
    item: dict


@dataclass(eq=False)
class Conn:
    """Одно WebSocket-подключение."""
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    subs: set[str] = field(default_factory=set)


async def _prompt(text: str, images: list[dict]):
    """Сообщение с картинками — в формате потокового ввода CLI."""
    content: list[dict] = [{"type": "image", "source": {"type": "base64", "media_type": im["media_type"], "data": im["data"]}}
                           for im in images]
    if text:
        content.append({"type": "text", "text": text})
    yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}


def _context_tokens(usage: dict | None) -> int | None:
    if not usage:
        return None
    total = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    return total or None


def _is_compact_summary(m: Any) -> bool:
    """Сообщение-пересказ, которое Claude Code вставляет после /compact."""
    content = (m.message or {}).get("content")
    if isinstance(content, list):
        content = next((b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"), "")
    return isinstance(content, str) and content.startswith("This session is being continued from a previous conversation")


async def _collect_caps(client: sdk.ClaudeSDKClient) -> dict:
    info = await client.get_server_info() or {}
    try:
        mcp = (await client.get_mcp_status() or {}).get("mcpServers") or []
    except Exception:
        mcp = []
    try:
        ctx = await client.get_context_usage() or {}
    except Exception:
        ctx = {}
    return {
        "commands": [{"name": c.get("name"), "description": c.get("description") or "",
                      "argumentHint": c.get("argumentHint") or "", "builtin": bool(c.get("builtin")),
                      "aliases": c.get("aliases") or []} for c in info.get("commands") or []],
        "agents": [{"name": a.get("name"), "description": a.get("description") or ""} for a in info.get("agents") or []],
        "mcp": [{"name": s.get("name"), "status": s.get("status"), "error": s.get("error"),
                 "transport": s.get("transport"), "source": s.get("source"), "scope": s.get("scope"),
                 "tools": len(s.get("tools") or [])} for s in mcp],
        "context": {"categories": [{k: c.get(k) for k in ("id", "name", "tokens", "kind")} for c in ctx.get("categories") or []],
                    "total": ctx.get("totalTokens"), "max": ctx.get("maxTokens"), "percentage": ctx.get("percentage")},
        "output_style": info.get("output_style"),
    }


def _merge_project_caps(caps: dict, folders: list[str]) -> dict:
    """Добавляет в возможности Claude скиллы и агентов остальных папок проекта (CLI видит только cwd)."""
    if not folders:
        return caps
    commands = caps.setdefault("commands", [])
    have = {c.get("name") for c in commands}
    for skill in skills.list_skills(folders, "claude"):
        if skill["scope"] != "project" or skill["name"] in have:
            continue
        commands.append({"name": skill["name"], "description": skill["description"],
                         "argumentHint": "", "builtin": False, "aliases": []})
        have.add(skill["name"])
    agents = caps.setdefault("agents", [])
    have_agents = {a.get("name") for a in agents}
    for agent in agent_defs.list_defs(folders, "claude"):
        if agent.get("scope") != "project" or agent.get("error") or agent["name"] in have_agents:
            continue
        agents.append({"name": agent["name"], "description": agent.get("description") or ""})
        have_agents.add(agent["name"])
    return caps


_B62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def repair_transcript(sid: str) -> int:
    """Заменяет в истории Claude Code id ответов сторонних прокси (resp_…, chatcmpl-…) на id вида msg_….

    Если сессия когда-то шла через Anthropic-совместимый прокси, CLI при продолжении передаёт id
    последнего ответа как diagnostics.previous_message_id, и API Anthropic отвечает 400.
    Меняются только эти id, остальной текст файла остаётся байт в байт. Возвращает число замен."""
    total = 0
    for path in (SYSTEM_DIR["claude"] / "projects").glob(f"*/{sid}.jsonl"):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        found = set()
        for line in data.splitlines():
            if b'"type":"assistant"' not in line:
                continue
            try:
                message = json.loads(line).get("message") or {}
            except ValueError:
                continue
            mid = message.get("id")
            if isinstance(mid, str) and mid and not mid.startswith("msg_") and message.get("model") != "<synthetic>":
                found.add(mid.encode())
        if not found:
            continue
        for old in found:
            digest = int.from_bytes(hashlib.sha256(old).digest(), "big")
            new = "msg_01" + "".join(_B62[(digest >> (6 * i)) % 62] for i in range(22))
            data = data.replace(b'"id":"' + old + b'"', b'"id":"' + new.encode() + b'"')
        tmp = path.with_suffix(".jsonl.tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        total += len(found)
        log.info("Сессия %s: заменено id ответов прокси: %d", sid, len(found))
    return total


def _size(n: int) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


class Worker:
    """Подключённый клиент Claude для одной сессии."""

    def __init__(self, mgr: Manager, sid: str, cwd: str, new: bool, base: list[dict]):
        self.mgr, self.sid, self.cwd, self.new = mgr, sid, cwd, new
        self.base = base  # история до запуска воркера
        self.items: list[dict] = []
        self.index: dict[str, dict] = {}
        self.seq = 0
        self.queue: asyncio.Queue[tuple[str, list[dict], str | None]] = asyncio.Queue()
        self.held_job: tuple[str, list[dict], str | None] | None = None  # взят из очереди, ждёт конца хода
        self.busy = False
        self.idle = asyncio.Event()  # выставляется в конце каждого хода
        self.idle.set()
        self.stops = 0  # счётчик нажатий «Стоп»
        self.closing = False
        self.client: sdk.ClaudeSDKClient | None = None
        self.cli_pid: int | None = None  # процесс CLI, записанный в журнал (agent_processes)
        self.perms: dict[str, Perm] = {}
        self.cli_mode: str | None = None  # режим, о котором сообщил CLI: агент может сам уйти в план
        self.model: str | None = None
        self.context: int | None = None  # сколько токенов контекста читает каждый шаг
        self.started_turn = 0.0
        self.account = mgr.account_for(sid, "claude")
        self.pending_job = None
        self._msg_id = ""
        self._stream_idx: dict[int, dict] = {}
        self._stream_open: list[dict] = []
        self.subagents = ClaudeAgents(self)  # субагенты, фоновые задачи, пробуждения
        self.interrupted = False
        self.last_output = time.monotonic()  # когда CLI последний раз что-то прислал
        self.stderr: deque[str] = deque(maxlen=STDERR_LINES)
        self.exit: dict | None = None  # CLI завершился сам, без нашей команды: что он оставил
        self.recoveries: list[float] = []
        self.reconnect = False  # настройки сменились, но переподключение ждёт фоновых субагентов
        self.task = asyncio.create_task(self._main(), name=f"worker:{sid}")

    # --- события ---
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
        queued = self.queue.qsize() + (1 if self.held_job is not None else 0) + (1 if self.pending_job is not None else 0)
        return {"running": self.busy, "queued": queued, "model": self.model,
                "started": self.started_turn if self.busy else None, "context": self.context}

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        if busy:
            self.idle.clear()
        else:
            self.idle.set()
        if not busy and getattr(self.mgr, "browser", None):
            self.mgr.browser.finish(self.sid)
        if busy:
            self.started_turn = time.time()
        self._emit({"op": "state", **self.state()})
        self.mgr.publish_all({"type": "status", "sid": self.sid, "running": busy})

    def snapshot(self) -> dict:
        return {"type": "snapshot", "sid": self.sid, "cwd": self.cwd, "items": self.base + self.items, "engine": "claude",
                "seq": self.seq, "state": self.state(), "prefs": self.mgr.prefs.get(self.sid)}

    # --- основной цикл ---
    async def _main(self) -> None:
        try:
            while True:
                try:
                    try:
                        again = await self._connection()
                    finally:
                        self._track_cli(None)
                    if again:
                        continue
                    error = None
                except Exception as e:
                    if self.exit is None:
                        raise
                    error = e  # CLI вышел с ненулевым кодом
                if not self._recover(error):
                    if error is not None:
                        raise error
                    break
        except Exception as e:
            log.exception("Сессия %s упала", self.sid)
            self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": f"{type(e).__name__}: {e}"})
        finally:
            self.closing = True
            self.client = None
            self._deny_all("Сессия закрыта")
            self.subagents.close()
            if self.busy:
                self._set_busy(False)
            self.mgr.worker_done(self)

    def _track_cli(self, client: Any) -> None:
        """Процесс CLI — в журнал, чтобы следующий сервер завершил его, если этот не успеет; None — CLI закрыт."""
        processes = getattr(self.mgr, "processes", None)
        if processes is None:
            return
        if client is None:
            processes.release(self.cli_pid)
            self.cli_pid = None
        else:
            self.cli_pid = getattr(getattr(getattr(client, "_transport", None), "_process", None), "pid", None)
            processes.add(self.cli_pid, self.sid)

    def _recover(self, error: Exception | None) -> bool:
        """CLI завершился сам. Если вместе с ним оборвалась работа — ход или фоновые субагенты, —
        перезапустить его и попросить агента продолжить; иначе просто закрыть сессию."""
        exit_info, self.exit = self.exit, None
        if exit_info is None:
            return False
        log.warning("Сессия %s: CLI завершился сам (код %s, ход %s, фоновых задач %d)%s%s",
                    self.sid, exit_info["code"], "шёл" if exit_info["busy"] else "не шёл",
                    len(exit_info["work"]), f", ошибка: {error}" if error else "",
                    "\n  stderr: " + "\n  stderr: ".join(exit_info["stderr"]) if exit_info["stderr"] else "")
        work = exit_info["work"]
        if not work and not exit_info["busy"]:
            return False  # ничего не прервалось: следующее сообщение запустит CLI заново
        now = time.time()
        self.recoveries = [t for t in self.recoveries if now - t < RECOVER_WINDOW]
        if len(self.recoveries) >= RECOVER_MAX:
            log.warning("Сессия %s: CLI завершается %d-й раз за %d мин — больше не перезапускаю",
                        self.sid, len(self.recoveries) + 1, RECOVER_WINDOW // 60)
            self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}",
                       "text": "Claude Code несколько раз подряд неожиданно завершился. Фоновая работа "
                               "прервана — напишите «продолжи», чтобы агент возобновил её."})
            return False
        self.recoveries.append(now)
        self.subagents.close()  # старые узлы умерли вместе с процессом
        self._add({"kind": "note", "id": f"note:{uuid.uuid4().hex}", "text": RECOVER_NOTE})
        if self.pending_job is None:  # отложенное до переподключения сообщение пользователя важнее
            self.pending_job = (RECOVER_PROMPT.format(reason=CLI_EXITED, work=interrupted_work(work, exit_info["busy"])), [])
        self.closing = False
        return True

    async def _connection(self) -> bool:
        self.exit = None
        self.reconnect = False
        self.stderr.clear()
        cfg, prefs = self.mgr.cfg, self.mgr.prefs.get(self.sid)
        self.account = self.mgr.account_for(self.sid, "claude")
        await asyncio.to_thread(self.mgr.accounts.prepare, self.account)
        if not self.new:
            await asyncio.to_thread(repair_transcript, self.sid)
        team = getattr(self.mgr, "team", None)
        is_worker = bool(team and team.is_worker(self.sid))  # исполнитель не делегирует и не читает чужие чаты
        lead = orchestrator.active(prefs.get("orchestrator"))
        native = orchestrator.native(lead, "claude", self.account.id) if lead else True
        mcp_servers = {}
        if not native and team:
            mcp_servers[TEAM_SERVER] = team.mcp_config(self.sid)
        elif not is_worker and (delegation := getattr(self.mgr, "delegation", None)):
            mcp_servers[DELEGATION_SERVER] = delegation.mcp_config(self.sid)
        if browser := getattr(self.mgr, "browser", None):
            mcp_servers["webapp_browser"] = browser.mcp_config(self.sid)
        if not is_worker and (chat_files := getattr(self.mgr, "chat_files", None)):
            mcp_servers[CHAT_SERVER] = chat_files.mcp_config(self.sid)
        if not is_worker and (chat_history := getattr(self.mgr, "chat_history", None)):
            mcp_servers[HISTORY_SERVER] = chat_history.mcp_config(self.sid)
        # MCP-серверы установленных аддонов (например, Linear) — встроенные имена важнее.
        mcp_servers = {**addons.claude_mcp(), **mcp_servers}
        override = getattr(self.mgr, "session_overrides", {}).get(self.sid) or {}
        get_folders = getattr(self.mgr, "session_folders", None)
        folders = get_folders(self.sid) if get_folders else (self.cwd,)
        options = sdk.ClaudeAgentOptions(
            cwd=self.cwd,
            cli_path=cli_binary("claude", cfg.cli_path),
            permission_mode=prefs["mode"],
            model=prefs["model"],
            effort=prefs["effort"],
            can_use_tool=self._can_use_tool,
            setting_sources=["user", "project", "local"],
            mcp_servers=mcp_servers,
            include_partial_messages=True,
            # тексты и размышления субагентов — для их живой ленты (по умолчанию только вызовы инструментов)
            forward_subagent_text=True,
            # остальные папки проекта и загруженные файлы читаются без запросов разрешения
            add_dirs=extra_folders(folders, self.cwd, str(cfg.data_dir / "uploads")),
            # Python в консоли Windows печатает в cp1251, а Claude Code читает вывод как UTF-8 —
            # кириллица превращалась в «������». Принудительно UTF-8 для всех команд сессии.
            env={**self.account.sdk_env(), **override.get("env", {})},
            **({"settings": override["settings"]} if override.get("settings") else {}),
            stderr=self.stderr.append,  # хвост — в лог, если CLI завершится сам
            # по умолчанию SDK принимает сообщения CLI до 1 МБ — картинка в высоком разрешении
            # (скриншот с телефона) в base64 больше, и сессия падала с CLIJSONDecodeError
            max_buffer_size=MAX_BUFFER,
            # без этого флага CLI отказывается переключаться в «Без вопросов» посреди сессии,
            # если она была запущена в другом режиме. Сам режим флаг не включает — только разрешает.
            extra_args={"allow-dangerously-skip-permissions": None},
            **orchestrator.options(prefs.get("orchestrator"), self.account.home, native=native),
            **({"disallowed_tools": ["Agent", "Task", "AskUserQuestion"]} if is_worker else {}),
            **({"session_id": self.sid} if self.new else {"resume": self.sid}),
        )
        async with sdk.ClaudeSDKClient(options=options) as client:
            self.client = client
            self._track_cli(client)
            # Поток CLI читается всё время жизни процесса, а не только от query() до result.
            # CLI сам начинает ход, когда завершается фоновая задача (Bash run_in_background,
            # фоновый агент). Если этот вывод не читать, буфер SDK (100 сообщений) заполняется,
            # CLI блокируется на stdout, а следующий query() — на stdin: взаимная блокировка,
            # которую не снимает даже «Стоп» (17.11, чат «Модель полки под микшер Fifine SC8»).
            reader = asyncio.create_task(self._read(client), name=f"reader:{self.sid}")
            try:
                while True:
                    job = self.pending_job
                    self.pending_job = None
                    if job is None:
                        job = await self._next_job(reader, cfg.idle_timeout)
                    if job is False:  # простой без работы или процесс CLI завершился
                        self.closing = True
                        return False
                    if job is not None:
                        self.held_job = job
                    stops = self.stops
                    if not await self._wait_idle(reader):
                        self.held_job = None
                        self.closing = True
                        return False
                    if job is not None:
                        job = self.held_job
                        self.held_job = None
                        if job is None:  # сообщение отменили, пока оно ждало конца хода
                            self._emit({"op": "state", **self.state()})
                            continue
                    if job is None:  # смена уровня размышления: переподключиться с новыми настройками
                        if self._agents_working() and not self.closing:
                            self.reconnect = True  # субагенты живут внутри CLI и умерли бы вместе с ним
                            continue
                        return not self.closing
                    if stops != self.stops:  # «Стоп», пока сообщение ждало конца хода CLI
                        self._emit({"op": "state", **self.state()})
                        continue
                    if (self.mgr.account_for(self.sid, "claude").id != self.account.id
                            or (self.reconnect and not self._agents_working())):
                        self.pending_job = job
                        return True
                    text, images, item_id = job_parts(job)
                    self._clear_queued(item_id)
                    self._set_busy(True)
                    try:
                        await client.query(_prompt(text, images) if images else text)
                    except BaseException:
                        self._end_turn()
                        raise
                    if not await self._wait_idle(reader):
                        self.closing = True
                        return False
            finally:
                if reader.done() and not reader.cancelled():
                    # Поток CLI кончился раньше, чем мы закрыли соединение: процесс завершился сам.
                    # Запоминаем, что оборвалось, до того как конец хода пометит синхронных субагентов.
                    process = getattr(getattr(client, "_transport", None), "_process", None)
                    self.exit = {"code": getattr(process, "returncode", None), "busy": self.busy,
                                 "work": [n for n in self.subagents.pending()
                                          if n.get("background") or n.get("kind") == "cron"],
                                 "stderr": list(self.stderr)}
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
                if self.busy:
                    self._end_turn()
        return False

    async def _read(self, client: sdk.ClaudeSDKClient) -> None:
        try:
            async for msg in client.receive_messages():
                self._on_message(msg)
        finally:
            self.idle.set()  # будит ожидающих: процесс завершился

    def _on_message(self, msg: Any) -> None:
        self.last_output = time.monotonic()
        if not self.busy and self._starts_turn(msg):
            self._set_busy(True)  # ход начал сам CLI: например, по уведомлению о фоновой задаче
        self._handle(msg)
        if isinstance(msg, sdk.ResultMessage):
            self._end_turn()

    @staticmethod
    def _starts_turn(msg: Any) -> bool:
        return isinstance(msg, (sdk.StreamEvent, sdk.AssistantMessage)) and not msg.parent_tool_use_id

    def _end_turn(self) -> None:
        self.subagents.end_turn(self.interrupted)
        self.interrupted = False
        self._close_streams()
        self._deny_all("Сессия остановлена")
        self._set_busy(False)

    async def _next_job(self, reader: asyncio.Task, idle_timeout: float):
        """Следующее сообщение из очереди; False — пора закрыть соединение."""
        while True:
            get = asyncio.ensure_future(self.queue.get())
            done, _ = await asyncio.wait({get, reader}, timeout=idle_timeout, return_when=asyncio.FIRST_COMPLETED)
            if get in done:
                return get.result()
            get.cancel()
            await asyncio.gather(get, return_exceptions=True)
            if reader in done:
                reader.result()  # ошибка процесса CLI уходит в _main
                return False
            # Во время самостоятельного хода CLI и пока работают фоновые субагенты, команды
            # и пробуждения соединение не закрываем: они живут внутри процесса CLI и умерли бы с ним.
            if not self.busy and not self._background_alive():
                return False

    def _background_alive(self) -> bool:
        if time.monotonic() - self.last_output > BACKGROUND_IDLE_LIMIT:
            return False  # CLI давно молчит: фоновая работа, скорее всего, зависла
        return bool(self.subagents.pending())

    def _agents_working(self) -> bool:
        return any(node.get("kind") == "agent" for node in self.subagents.pending())

    async def _wait_idle(self, reader: asyncio.Task) -> bool:
        """Ждёт конца текущего хода. False — процесс CLI завершился раньше."""
        while self.busy and not reader.done():
            await self.idle.wait()
        if reader.done():
            reader.result()
            return False
        return True

    def _handle(self, msg: Any) -> None:
        if isinstance(msg, sdk.StreamEvent):
            if not msg.parent_tool_use_id:
                self._stream(msg.event)
        elif isinstance(msg, sdk.AssistantMessage):
            if msg.parent_tool_use_id:
                self.subagents.sub_assistant(msg)
                return
            ctx = _context_tokens(msg.usage)
            if ctx and ctx != self.context:
                self.context = ctx
                self._emit({"op": "state", **self.state()})
            for b in msg.content:
                if isinstance(b, sdk.TextBlock):
                    self._finalize("text", b.text)
                elif isinstance(b, sdk.ThinkingBlock):
                    self._finalize("thinking", b.thinking)
                elif isinstance(b, sdk.ToolUseBlock):
                    self.subagents.tool_use(b)
                    if b.id in self.index:
                        self._patch(b.id, input=b.input, streaming=False)
                    else:
                        self._add({"kind": "tool", "id": b.id, "name": b.name, "input": b.input, "result": None})
            if msg.error:
                text = " ".join(b.text for b in msg.content if isinstance(b, sdk.TextBlock))
                limit = claude_limit(msg.error, text, self.mgr.limits_by.get(self.account.id), self.account.id)
                self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": f"Ошибка API: {msg.error}",
                           **({"limit": limit} if limit else {})})
        elif isinstance(msg, sdk.UserMessage):
            if msg.parent_tool_use_id:
                self.subagents.sub_user(msg)
                return
            if not isinstance(msg.content, list):
                return
            for b in msg.content:
                if isinstance(b, sdk.ToolResultBlock):
                    text = result_text(b.content)
                    self._patch(b.tool_use_id, result={"text": text, "is_error": bool(b.is_error)})
                    self.subagents.tool_result(b.tool_use_id, text, bool(b.is_error), msg.tool_use_result)
        elif isinstance(msg, sdk.ResultMessage):
            if self.mgr.hooks:
                self.mgr.hooks.turn_done(self.sid, msg)
            self._add({"kind": "result", "id": f"res:{uuid.uuid4().hex}", "duration_ms": msg.duration_ms,
                       "num_turns": msg.num_turns, "is_error": msg.is_error, "usage": msg.usage,
                       "subtype": msg.subtype, "errors": msg.errors})
        elif isinstance(msg, (sdk.TaskStartedMessage, sdk.TaskProgressMessage, sdk.TaskUpdatedMessage,
                              sdk.TaskNotificationMessage)):
            self.subagents.task(msg)
        elif isinstance(msg, sdk.RateLimitEvent):
            self.mgr.update_limits(self.account.id, msg.rate_limit_info.raw or {})
            if not ((team := getattr(self.mgr, "team", None)) and team.is_worker(self.sid)):  # скрытая сессия
                self.mgr.activity.quota_sample(self.sid, (self.mgr.limits_by.get(self.account.id) or {}).get("windows"))
        elif isinstance(msg, sdk.SystemMessage) and msg.subtype == "status" and msg.data.get("permissionMode"):
            self.cli_mode = msg.data["permissionMode"]
        elif isinstance(msg, sdk.SystemMessage) and msg.subtype == "compact_boundary":
            # после /compact старый размер контекста неактуален; точный придёт со следующим ответом
            self.context = None
            self._emit({"op": "state", **self.state()})
        elif isinstance(msg, sdk.SystemMessage) and msg.subtype == "init":
            self.new = False
            self.cli_mode = msg.data.get("permissionMode") or self.cli_mode
            self.model = msg.data.get("model")
            sid = msg.data.get("session_id")
            if sid and sid != self.sid:
                log.warning("Сессия %s продолжилась под id %s", self.sid, sid)
            self._emit({"op": "state", **self.state()})

    def _stream(self, ev: dict) -> None:
        t = ev.get("type")
        if t == "message_start":
            self._msg_id = (ev.get("message") or {}).get("id") or uuid.uuid4().hex
            self._stream_idx = {}
        elif t == "content_block_start":
            cb, idx = ev.get("content_block") or {}, ev.get("index", 0)
            kind = cb.get("type")
            if kind in ("text", "thinking"):
                item = self._add({"kind": kind, "id": f"{self._msg_id}:{idx}", "text": "", "streaming": True})
                self._stream_idx[idx] = item
                self._stream_open.append(item)
            elif kind == "tool_use" and cb.get("id") and cb["id"] not in self.index:
                self._add({"kind": "tool", "id": cb["id"], "name": cb.get("name", "?"), "input": {},
                           "result": None, "streaming": True})
        elif t == "content_block_delta":
            item = self._stream_idx.get(ev.get("index", 0))
            d = ev.get("delta") or {}
            if item is not None and d.get("type") in ("text_delta", "thinking_delta"):
                s = d.get("text") or d.get("thinking") or ""
                if s:
                    item["text"] += s
                    self._emit({"op": "delta", "id": item["id"], "text": s})

    def _finalize(self, kind: str, text: str) -> None:
        for item in self._stream_open:
            if item["kind"] == kind:
                self._stream_open.remove(item)
                self._patch(item["id"], text=text or item["text"], streaming=False)
                return
        if text.strip():
            self._add({"kind": kind, "id": f"{kind}:{uuid.uuid4().hex}", "text": text})

    def _close_streams(self) -> None:
        for item in self._stream_open:
            self._patch(item["id"], streaming=False)
        self._stream_open.clear()
        for item in self.items:
            if item.get("streaming"):
                self._patch(item["id"], streaming=False)

    # --- управление ---
    def _take_entries(self) -> list:
        """Все сообщения очереди: сначала отложенные (до переподключения и до конца хода), затем остальные."""
        entries = []
        if self.pending_job is not None:
            entries.append(self.pending_job)
            self.pending_job = None
        if self.held_job is not None:
            entries.append(self.held_job)
            self.held_job = None
        while not self.queue.empty():
            entries.append(self.queue.get_nowait())
        return entries

    def _put_entries(self, entries: list) -> None:
        self.held_job = None
        for entry in entries:
            self.queue.put_nowait(entry)

    @staticmethod
    def _entry_item_id(entry) -> str | None:
        return None if entry is None else job_parts(entry)[2]

    def _clear_queued(self, item_id: str | None) -> None:
        if item_id and (item := self.index.get(item_id)) and item.get("queued"):
            self._patch(item_id, queued=False)

    def _cancel_queue(self) -> None:
        """Снять с очереди все сообщения (текущий выполняющийся ход не трогаем)."""
        for entry in self._take_entries():
            item_id = self._entry_item_id(entry)
            if item_id and (item := self.index.get(item_id)) and not item.get("cancelled"):
                self._patch(item_id, queued=False, cancelled=True)

    def cancel_queued(self, item_id: str) -> bool:
        entries = self._take_entries()
        target = next((e for e in entries if self._entry_item_id(e) == item_id), None)
        if target is None:
            self._put_entries(entries)
            return False
        self._put_entries([e for e in entries if e is not target])
        self._patch(item_id, queued=False, cancelled=True)
        self._emit({"op": "state", **self.state()})
        return True

    async def send_queued_now(self, item_id: str) -> bool:
        """Поднять сообщение из очереди первым и прервать текущий ход, сохранив остальную очередь."""
        entries = self._take_entries()
        pos = next((i for i, e in enumerate(entries) if self._entry_item_id(e) == item_id), None)
        if pos is None:
            self._put_entries(entries)
            return False
        selected = entries[pos]
        rest = entries[:pos] + entries[pos + 1:]
        # перед остальными ходами, но после служебных меток (None — переподключение с новыми настройками)
        insert = next((i for i, e in enumerate(rest) if e is not None), len(rest))
        rest.insert(insert, selected)
        self._put_entries(rest)
        self._emit({"op": "state", **self.state()})
        await self.interrupt()
        return True

    async def interrupt(self) -> None:
        """Прервать текущий ход, не очищая очередь."""
        if not self.busy:
            return
        if getattr(self.mgr, "browser", None):
            self.mgr.browser.finish(self.sid)
        self.interrupted = True
        self._deny_all("Пользователь остановил выполнение")
        if self.client:
            await self.client.interrupt()

    def send(self, text: str, images: list[dict]) -> None:
        media = [f"data:{im['media_type']};base64,{im['data']}" for im in images]
        queued = self.busy or self.held_job is not None or self.pending_job is not None or not self.queue.empty()
        item = self._add({"kind": "user", "id": f"u:{uuid.uuid4().hex}", "text": text, "images": len(images),
                          "media": media, **({"queued": True} if queued else {})})
        self.queue.put_nowait((text, images, item["id"]))
        if self.busy or queued:
            self._emit({"op": "state", **self.state()})

    def resume(self, prompt: str, note: str) -> None:
        """Служебный ход: в чате видна только заметка, агент получает поручение продолжить работу."""
        self._add({"kind": "note", "id": f"note:{uuid.uuid4().hex}", "text": note})
        self.queue.put_nowait((prompt, [], None))

    async def stop(self) -> None:
        if getattr(self.mgr, "browser", None):
            self.mgr.browser.finish(self.sid)
        self.stops += 1
        self.interrupted = True
        self._cancel_queue()
        self._emit({"op": "state", **self.state()})
        self._deny_all("Пользователь остановил выполнение")
        if self.client and self.busy:
            await self.client.interrupt()

    async def apply_prefs(self, model: str | None, mode: str | None, effort_changed: bool = False) -> None:
        if mode and self.client:
            await self.client.set_permission_mode(mode)
            self.cli_mode = mode
        if model is not None or effort_changed:
            # Reconnect after the current turn, preserving queued messages and the session id.
            self.queue.put_nowait(None)

    # --- разрешения ---
    def _removal_allowed(self, tool_name: str, reason: str | None) -> bool:
        """Проверка удаления в режиме «Без подтверждений». Остальные запросы (вопросы агента, выход
        из плана, правила ask, MCP) по-прежнему решает пользователь."""
        return (tool_name in ("Bash", "Monitor") and bool(REMOVAL_CHECK.match(reason or ""))
                and self.mgr.prefs.get(self.sid)["mode"] == "bypassPermissions"
                and self.cli_mode in (None, "bypassPermissions"))

    async def _can_use_tool(self, tool_name: str, tool_input: dict, ctx: sdk.ToolPermissionContext):
        # делегирование, поручения исполнителям и отправка файлов пользователю в чат не требуют подтверждения
        if tool_name in (f"mcp__{DELEGATION_SERVER}__list_workers", f"mcp__{DELEGATION_SERVER}__delegate",
                         f"mcp__{TEAM_SERVER}__assign", f"mcp__{TEAM_SERVER}__wait",
                         f"mcp__{CHAT_SERVER}__{CHAT_TOOL}", f"mcp__{HISTORY_SERVER}__{HISTORY_TOOL}"):
            return sdk.PermissionResultAllow()
        if self._removal_allowed(tool_name, ctx.decision_reason):
            return sdk.PermissionResultAllow()
        token = secrets.token_urlsafe(9)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        item = self._add({
            "kind": "permission", "id": f"perm:{token}", "token": token, "tool": tool_name,
            "input": tool_input, "tool_use_id": ctx.tool_use_id, "title": ctx.title,
            "reason": ctx.decision_reason, "description": ctx.description,
            "can_always": bool(ctx.suggestions), "state": "pending",
            "agent_id": getattr(ctx, "agent_id", None),  # запрос от субагента
        })
        self.perms[token] = Perm(fut, list(ctx.suggestions or []), item)
        self.mgr.publish_all({"type": "attention", "sid": self.sid, "tool": tool_name})
        if self.mgr.hooks:
            self.mgr.hooks.attention(self.sid, tool_name)
        try:
            choice, message, updated_input = await asyncio.wait_for(fut, PERMISSION_TIMEOUT)
        except asyncio.TimeoutError:
            choice, message, updated_input = "deny", "Нет ответа пользователя", None
        finally:
            perm = self.perms.pop(token, None)
        self._patch(item["id"], state={"allow": "allowed", "always": "always"}.get(choice, "denied"))
        if choice == "allow":
            return sdk.PermissionResultAllow(updated_input=updated_input)
        if choice == "always":
            return sdk.PermissionResultAllow(updated_input=updated_input,
                                             updated_permissions=perm.suggestions if perm else None)
        return sdk.PermissionResultDeny(message=message or "Пользователь запретил это действие")

    def resolve(self, token: str, choice: str, message: str | None, updated_input: dict | None) -> bool:
        perm = self.perms.get(token)
        if not perm or perm.future.done():
            return False
        perm.future.set_result((choice, message, updated_input))
        return True

    async def stop_agent(self, node: dict) -> None:
        await self.subagents.stop(node)

    def _deny_all(self, message: str) -> None:
        for perm in list(self.perms.values()):
            if not perm.future.done():
                perm.future.set_result(("deny", message, None))


class Manager:
    def __init__(self, cfg: Config, env_path=None):
        self.cfg = cfg
        self.prefs = Prefs(cfg)
        self.accounts = Accounts(cfg.data_dir, env_path, getattr(cfg, "cli_path", None))
        self.codex = CodexStore(cfg.data_dir, lambda sid: self.account_for(sid, "codex"),
                                native_allowed=lambda cwd: cfg.path_allowed(cwd)
                                and not sessinfo.is_internal_workspace(cwd, cfg.data_dir))
        self.api = providers.Store(cfg.data_dir)
        self.api_protocols: dict[tuple[str, str], str] = {}  # (провайдер, модель) → протокол, который сработал
        self.api_no_tools: set[tuple[str, str]] = set()  # модели, отказавшиеся от инструментов
        self.codex_limits = SubscriptionLimits()
        self.claude_resets = LimitResets(lambda: installed_version("claude", getattr(cfg, "cli_path", None)))
        self.workers: dict[str, Worker] = {}
        self.cli_paused: dict[str, asyncio.Event] = {}
        self.hooks: Any = None  # планировщик заданий
        self.shutting_down = False
        # Сессии шагов сценариев: свои настройки Claude Code (запреты) и окружение (Git без push).
        self.session_overrides: dict[str, dict] = {}
        self.limits_path = cfg.data_dir / "limits.json"
        try:
            data = json.loads(self.limits_path.read_text("utf-8"))
        except (OSError, ValueError):
            data = {}
        self.limits_by: dict[str, dict] = data
        self.conns: set[Conn] = set()
        self.subs: dict[str, set[Conn]] = {}
        # Проекты с папками должны быть загружены до чатов: чаты ссылаются на projectId.
        self.projects = Projects(cfg, on_change=lambda items: self.publish_all({"type": "projects_changed", "items": items}))
        self.conversations = Conversations(self)
        self.activity = Activity(self)
        self.agents = Registry(self, cfg.data_dir / "agents")
        self.processes = AgentProcesses(cfg.data_dir / "agent-processes.json")
        self.agents.loaders = {"claude": ClaudeAgentsLoader(), "codex": CodexAgentsLoader(self.codex)}
        self.delegation = Delegation(self)
        self.team = Team(self)
        self.chat_files = ChatFiles(cfg)
        self.limit_waits = LimitWaits(self)
        self.chat_history = ChatHistory(self)

    # --- папки чата и проекта ---
    def folders_for(self, cwd: str | None, project_id: str | None) -> tuple[str, ...]:
        """Папки проекта для чата (папка чата первой) или только его рабочая папка."""
        projects = getattr(self, "projects", None)
        folders = projects.folders_of(project_id) if projects is not None and project_id else []
        if not folders:
            return (cwd,) if cwd else ()
        key = norm_path(cwd) if cwd else None
        first = [folder for folder in folders if key and norm_path(folder) == key]
        return tuple(first + [folder for folder in folders if not (key and norm_path(folder) == key)])

    @staticmethod
    def _chat_of(sid: str, conversations):
        return conversations.owners.get(sid) or conversations.chats.get(sid)

    def _stored(self, sid: str) -> dict | None:
        for store in (self.codex, self.api):
            try:
                data = store.get(sid)
            except Exception:
                data = None
            if isinstance(data, dict):
                return data
        return None

    def _simple_workspace(self, cwd: str | None) -> bool:
        """Рабочая папка простого чата (data/chats/<sid> или старый data/workspaces/<sid>)."""
        if not cwd:
            return False
        parent = Path(norm_path(cwd)).parent
        return any(parent == Path(norm_path(str(self.cfg.data_dir / name))) for name in ("chats", "workspaces"))

    def session_folders(self, sid: str) -> tuple[str, ...]:
        """Все папки, доступные сессии: папки проекта для чата проекта, иначе только её папка."""
        if (team := getattr(self, "team", None)) and team.is_worker(sid):
            sid = team.lead_of(sid)  # исполнителю — папки владельца
        chat = self._chat_of(sid, self.conversations)
        if chat is not None:
            return self.folders_for(chat.data.get("cwd"), chat.data.get("projectId"))
        data = self._stored(sid)
        if data is not None:
            return self.folders_for(data.get("cwd"), data.get("projectId"))
        cwd = getattr(self.workers.get(sid), "cwd", None)
        return (cwd,) if cwd else ()

    def session_skill_folders(self, sid: str) -> tuple[str, ...]:
        """Папки для проектных скиллов и агентов; пусто у простого чата — только личные."""
        if (team := getattr(self, "team", None)) and team.is_worker(sid):
            sid = team.lead_of(sid)
        chat = self._chat_of(sid, self.conversations)
        if chat is not None:
            if not chat.data.get("projectId") and not chat.data.get("folder"):
                return ()
            return self.folders_for(chat.data.get("cwd"), chat.data.get("projectId"))
        data = self._stored(sid)
        if data is not None:
            cwd = data.get("cwd")
            if not cwd or self._simple_workspace(cwd):
                return ()
            return self.folders_for(cwd, data.get("projectId"))
        cwd = getattr(self.workers.get(sid), "cwd", None)
        if not cwd or self._simple_workspace(cwd):
            return ()
        return (cwd,)

    @staticmethod
    def _session_cwd(info: sdk.SDKSessionInfo | None, cwd: str | None) -> str | None:
        """Рабочая папка нативной сессии Claude.

        В транскрипте записана папка, где сессия началась. Простые чаты переехали из data/workspaces
        в data/chats, и старой папки уже нет — тогда верна папка из данных чата.
        """
        if info is None or not info.cwd:
            return cwd
        return cwd if cwd and not os.path.isdir(info.cwd) else info.cwd

    async def start_accounts(self) -> None:
        await asyncio.to_thread(self.accounts.repair)
        await self.accounts.discover()
        for chat in self.conversations.chats.values():
            chat.normalize_accounts()
        self.accounts_changed()

    def resume_turns(self, lost: dict[str, list[dict]] | None = None, *, retries: dict[str, int] | None = None) -> list[str]:
        """Продолжить чаты, ход в которых прервался остановкой или падением сервера.
        lost — оборванная фоновая работа по сессиям агентов: уходит в то же поручение и из lost убирается."""
        lost = {} if lost is None else lost
        started = []
        for chat in list(self.conversations.chats.values()):
            plan = chat.resume_pending
            if not plan:
                continue
            child = plan.get("sid") or chat.data["agents"][plan["engine"]]["sid"]
            if chat.data.get("deleted") or chat.sid in self.limit_waits.items:
                lost.pop(child, None)
                continue
            if chat.busy or (chat.task and not chat.task.done()):
                continue
            try:
                if self.cfg.path_allowed(chat.data["cwd"]) and chat.start_resume(interrupted_work(lost.get(child) or [])):
                    lost.pop(child, None)
                    started.append(chat.sid)
                else:
                    lost.pop(child, None)
                    chat.discard_recovery()
                    log.warning("Невозможно продолжить чат %s: проверьте папку и сессию", chat.sid)
            except Exception:
                log.exception("Не удалось возобновить чат %s", chat.sid)
                if retries is not None:
                    retries[chat.sid] = retries.get(chat.sid, 0) + 1
                    if retries[chat.sid] >= 3:
                        chat.discard_recovery()
                        log.error("Попытки возобновления чата %s исчерпаны", chat.sid)
        if started:
            log.info("Возобновляю прерванные чаты после перезапуска: %s", ", ".join(started))
        return started

    def account_ids(self, sid: str) -> dict:
        chat = self.conversations.chats.get(sid) or self.conversations.owners.get(sid)
        if chat:
            return chat.account_ids()
        return {e: self.accounts.owner(sid, e) for e in ENGINES}

    def account_for(self, sid: str, engine: str):
        return self.accounts.for_engine(engine, self.account_ids(sid)[engine])

    def engine_of(self, sid: str) -> str:
        return "codex" if self.codex.exists(sid) else "api" if self.api.exists(sid) else "claude"

    def accounts_changed(self, account=None) -> None:
        if account and account.engine == "codex":
            self.codex_limits.invalidate(account.id)
            self.publish_all({"type": "limits", "engine": "codex", "id": account.id})
        self.publish_all({"type": "accounts", **self.accounts.public()})
        self.publish_all({"type": "sessions_changed"})

    def bind_default(self, sid: str, engine: str, account_id: str | None = None) -> None:
        account = self.accounts.for_engine(engine, account_id)
        self.accounts.bind(sid, account.id if account.id in self.accounts.items else None)

    def set_session_account(self, sid: str, engine: str, account_id: str) -> dict:
        self.accounts.require_ready(account_id, engine)
        chat = self.conversations.get(sid)
        child = chat.set_account(engine, account_id) if chat else sid
        self.accounts.bind(child, account_id)
        worker = self.workers.get(child)
        if engine == "claude" and worker and worker.account.id != account_id and not worker.closing:
            worker.queue.put_nowait(None)
        ids = self.account_ids(sid)
        self._publish(sid, {"type": "session_accounts", "sid": sid, "accounts": ids})
        self.publish_all({"type": "sessions_changed"})
        return {"accounts": ids}

    async def delete_account(self, account_id: str) -> None:
        account = self.accounts.require(account_id)
        job = self.accounts.jobs.get(account_id)
        if job and job.active:
            raise ValueError("Сначала завершите или отмените вход")
        team = getattr(self, "team", None)
        if self.delegation.account_in_use(account_id) or (team and team.account_in_use(account_id)):
            raise ValueError("Дождитесь окончания поручения на этом аккаунте")
        workers = [w for w in self.workers.values() if getattr(w.account, "id", None) == account_id]
        if any(w.busy or not w.queue.empty() or getattr(w, "pending_job", None) for w in workers):
            raise ValueError("Дождитесь окончания ответа на этом аккаунте")
        self.accounts.deleting.add(account_id)
        try:
            for worker in workers:
                worker.task.cancel()
            await asyncio.gather(*(w.task for w in workers), return_exceptions=True)
            if account.kind not in ("token", "api") and account.engine != "api":
                args = ("auth", "logout") if account.engine == "claude" else ("logout",)
                try:
                    result = await asyncio.to_thread(cli_run, account, *args,
                                                      cli_path=self.cfg.cli_path if account.engine == "claude" else None)
                except ValueError:
                    # An unconfigured managed account can still be removed without an installed CLI.
                    if account.kind != "managed":
                        raise
                else:
                    if result.returncode and "not logged in" not in (result.stdout + result.stderr).lower():
                        raise ValueError("CLI не подтвердил выход из аккаунта. Повторите попытку.")
            if account.kind == "managed":
                if account.home != self.accounts.root / account.id or self.accounts.root.is_symlink() or self.accounts.root.is_junction():
                    raise ValueError("Некорректная папка аккаунта")
                await asyncio.to_thread(remove_managed_directory, account.home)
            self.accounts.forget(account)
            self.limits_by.pop(account_id, None)
            save_json(self.limits_path, self.limits_by)
            for chat in self.conversations.chats.values():
                chat.normalize_accounts()
            self.accounts_changed(account)
        finally:
            self.accounts.deleting.discard(account_id)

    # --- подписчики ---
    def connect(self, conn: Conn) -> None:
        self.conns.add(conn)

    def disconnect(self, conn: Conn) -> None:
        self.conns.discard(conn)
        for sid in conn.subs:
            self.subs.get(sid, set()).discard(conn)

    def publish(self, sid: str, msg: dict) -> None:
        event = msg.get("ev") or {}
        team = getattr(self, "team", None)
        if team and team.is_worker(sid):
            team.observe(sid, msg)  # сессию исполнителя видно только узлом в реестре ведущего
            return
        if event.get("op") == "state" and event.get("running") is False:
            self.delegation.end_turn(sid)
            if team:
                team.end_turn(sid)
        self.activity.observe(sid, msg)
        chat = self.conversations.owners.get(sid)
        if chat:
            chat.receive(sid, msg)
            return
        self._publish(sid, msg)

    def _publish(self, sid: str, msg: dict) -> None:
        self.limit_waits.observe(sid, msg)
        for conn in self.subs.get(sid, ()):
            conn.queue.put_nowait(msg)

    def publish_all(self, msg: dict) -> None:
        child = msg.get("sid")
        team = getattr(self, "team", None)
        if team and child and team.is_worker(child):
            if msg.get("type") != "attention":
                return
            child = team.lead_of(child)
            msg = {**msg, "sid": child}
        chat = self.conversations.owners.get(child)
        if chat:
            if msg.get("type") == "status":
                return  # Shared queue owns running status across native turns.
            msg = {**msg, "sid": chat.sid}
        self._publish_all(msg)

    def _publish_all(self, msg: dict) -> None:
        for conn in self.conns:
            conn.queue.put_nowait(msg)

    async def subscribe(self, conn: Conn, sid: str, cwd: str | None = None) -> None:
        chat = self.conversations.get(sid)
        if chat:
            if not self.cfg.path_allowed(chat.data["cwd"]):
                raise ValueError("Папка проекта не разрешена")
            # Диск читаем до снимка: после него ни одного await — снимок чата, исполнители и подписка
            # попадают в очередь одним шагом, и события хода (например, снятие streaming) не теряются.
            agents_snap = await self.agents.snapshot(sid)
            conn.queue.put_nowait(chat.snapshot())
            conn.queue.put_nowait(agents_snap)
            self._attach(conn, sid)
            return
        worker = self.workers.get(sid)
        snap = None
        if worker is None and self.codex.exists(sid):
            data = await asyncio.to_thread(self.codex.get, sid) or {}
            if not self.cfg.path_allowed(data.get("cwd")):
                raise ValueError("Папка проекта не разрешена")
            worker = self.workers.get(sid)  # A turn may have started while reading the rollout.
            snap = {"type": "snapshot", "sid": sid, "cwd": data.get("cwd"), "items": data.get("items", []), "engine": "codex",
                    "seq": 0, "state": {"running": False, "queued": 0, "model": None, "started": None,
                                        "context": data.get("context"), "context_window": data.get("context_window"),
                                        "context_usage": data.get("context_usage"), "context_model": data.get("context_model")},
                    "prefs": self.prefs.get(sid)}
        elif worker is None:
            items, info, ctx = await asyncio.to_thread(self._load_full, sid)
            worker = self.workers.get(sid)  # мог запуститься, пока читали диск
            if worker is None:
                if info and not self.cfg.path_allowed(info.cwd):
                    raise ValueError("Папка проекта не разрешена")
                snap = {"type": "snapshot", "sid": sid, "cwd": (info.cwd if info else cwd), "items": items, "engine": "claude",
                        "seq": 0, "state": {"running": False, "queued": 0, "model": None, "started": None, "context": ctx},
                        "prefs": self.prefs.get(sid)}
        agents_snap = await self.agents.snapshot(sid)
        current = self.workers.get(sid)  # мог запуститься или закрыться, пока читали исполнителей
        if current is not None:
            snap = current.snapshot()
        elif snap is None and worker is not None:
            snap = worker.snapshot()  # воркер закрылся во время чтения — отдаём его последний снимок
        snap["accounts"] = self.account_ids(sid)
        conn.queue.put_nowait(snap)
        conn.queue.put_nowait(agents_snap)
        self._attach(conn, sid)

    def _attach(self, conn: Conn, sid: str) -> None:
        conn.subs.add(sid)
        self.subs.setdefault(sid, set()).add(conn)

    def unsubscribe(self, conn: Conn, sid: str) -> None:
        conn.subs.discard(sid)
        self.subs.get(sid, set()).discard(conn)

    @staticmethod
    def _load_full(sid: str) -> tuple[list[dict], sdk.SDKSessionInfo | None, int | None]:
        info = sessinfo.get_session_info(sid)
        if info is None:
            return [], None, None
        msgs = sdk.get_session_messages(sid)
        ctx = None
        for m in reversed(msgs):
            if m.type == "user" and _is_compact_summary(m):
                break  # после сжатия ответов ещё не было — старый размер неактуален
            if m.type == "assistant" and not m.parent_tool_use_id:
                ctx = _context_tokens((m.message or {}).get("usage"))
                if ctx:
                    break
        return convert(msgs), info, ctx

    @staticmethod
    def _load(sid: str) -> tuple[list[dict], sdk.SDKSessionInfo | None]:
        info = sessinfo.get_session_info(sid)
        if info is None:
            return [], None
        return convert(sdk.get_session_messages(sid)), info

    # --- управление сессиями ---
    @asynccontextmanager
    async def pause_cli(self, engine: str):
        """Закрыть простаивающие процессы перед заменой CLI. Новые ходы дождутся установки."""
        workers = [w for w in self.workers.values() if w.account and w.account.engine == engine]
        if (self.running() or any(w.busy or not w.queue.empty() or getattr(w, "pending_job", None)
                                  or self.agents.active(w.sid) for w in workers)
                or any(job.active and job.account.engine == engine for job in self.accounts.jobs.values())
                or any(run.account.engine == engine for run in self.delegation.jobs.values())
                or ((team := getattr(self, "team", None)) and team.engine_in_use(engine))):
            raise ValueError("Дождитесь окончания работы агентов и входа в аккаунт.")
        ready = self.cli_paused[engine] = asyncio.Event()
        try:
            for worker in workers:
                if not worker.closing:
                    worker.closing = True
                    worker.queue.put_nowait(None)
            if workers:
                _, pending = await asyncio.wait([w.task for w in workers], timeout=30)
                if pending:
                    raise ValueError("CLI ещё занят. Повторите обновление позже.")
            yield
        finally:
            del self.cli_paused[engine]
            ready.set()

    async def _ready_worker(self, sid: str):
        worker = self.workers.get(sid)
        if worker is not None and worker.closing:
            await worker.task
        if self.cli_paused and (ready := self.cli_paused.get(self.engine_of(sid))):
            await ready.wait()
        return self.workers.get(sid)

    async def send(self, sid: str, text: str, cwd: str | None, images: list[dict] | None = None,
                   files: list[dict] | None = None, *, engine: str | None = None, _native: bool = False,
                   skill_mentions: list[str] | None = None) -> None:
        chat = self.conversations.get(sid) if not _native else None
        if chat:
            if not self.cfg.path_allowed(chat.data["cwd"]):
                raise ValueError("Папка проекта не разрешена")
            self._continued(sid, text)
            chat.send(text, images or [], files or [], engine or chat.engine, skill_mentions=skill_mentions)
            return
        if self.codex.exists(sid) and text.strip() == '/compact' and not images and not files:
            await self.compact(sid, _native=True)
            return
        if files:
            nl = chr(10)
            lines = nl.join(f"- {f['name']} — {f['path']} ({_size(f['size'])})" for f in files)
            text = (text + nl + nl if text else "") + "📎 Вложения (файлы на ПК):" + nl + lines
        worker = await self._worker(sid, cwd)
        owner = self.conversations.owners.get(sid) if _native else None
        if owner and owner.active_sid == sid and owner.stopped:
            return
        if not _native:
            self._continued(sid, text)
        if skill_mentions and isinstance(worker, (CodexWorker, ApiWorker)):
            worker.send(text, images or [], skill_mentions=skill_mentions)
        else:
            worker.send(text, images or [])

    def _continued(self, sid: str, text: str) -> None:
        """Пользователь написал в чат сам, с любого профиля: продолжать задачу после лимита уже не нужно.
        Сжатие истории работу не продолжает."""
        if text.strip() != "/compact":
            self.limit_waits.cancel(sid)

    async def resume(self, sid: str, engine: str, prompt: str, note: str) -> None:
        """Агент продолжает прерванную работу: в чате видна заметка, а не сообщение пользователя."""
        chat = self.conversations.get(sid)
        if chat:
            if not self.cfg.path_allowed(chat.data["cwd"]):
                raise ValueError("Папка проекта не разрешена")
            chat.resume(engine, prompt, note)
            return
        worker = await self._worker(sid, None)
        if worker.busy or not worker.queue.empty():
            return  # пока поднималась сессия, пользователь написал сам
        worker.resume(prompt, note)

    def add_note(self, sid: str, text: str) -> None:
        if chat := self.conversations.chats.get(sid):
            chat.add({"kind": "note", "id": uuid.uuid4().hex, "text": text})
            chat.save()

    async def _worker(self, sid: str, cwd: str | None):
        worker = await self._ready_worker(sid)
        if worker is None and self.api.exists(sid):
            data = self.api.get(sid)
            if not data:
                raise ValueError("История API-агента повреждена")
            worker = ApiWorker(self, sid, data)
            self.workers[sid] = worker
            self.publish(sid, worker.snapshot())
        if worker is None and self.codex.exists(sid):
            data = self.codex.get(sid)
            if not data or not self.cfg.path_allowed(data.get("cwd")):
                raise ValueError("Папка проекта не разрешена")
            if sid not in self.conversations.owners and sid not in self.accounts.sessions:
                self.bind_default(sid, "codex", self.accounts.owner(sid, "codex") if data.get("thread") else None)
            worker = make_codex_worker(self, sid, data)
            self.workers[sid] = worker
            snap = worker.snapshot()
            self.publish(sid, snap)
            if sid not in self.conversations.owners:
                self.publish_all({"type": "sessions_changed"})
        return worker or await self._claude_worker(sid, cwd)

    async def _claude_worker(self, sid: str, cwd: str | None) -> Worker:
        info = await asyncio.to_thread(sessinfo.get_session_info, sid)
        if cwd is None and (chat := self.conversations.owners.get(sid)):
            cwd = chat.data["cwd"]
        cwd = self._session_cwd(info, cwd)
        if not cwd or not self.cfg.path_allowed(cwd):
            raise ValueError("Папка проекта не разрешена")
        base, ctx = ([], None) if info is None else (lambda r: (r[0], r[2]))(await asyncio.to_thread(self._load_full, sid))
        # Пока читали историю, могла начаться установка или подключиться другая вкладка.
        if existing := await self._ready_worker(sid):
            return existing
        if sid not in self.conversations.owners and sid not in self.accounts.sessions:
            self.bind_default(sid, "claude", self.accounts.owner(sid, "claude") if info else None)
        worker = Worker(self, sid, cwd, new=info is None, base=base)
        worker.context = ctx
        self.workers[sid] = worker
        # подписчики сессии получают свежий снимок, чтобы дальше идти по seq воркера
        snap = worker.snapshot()
        self.publish(sid, snap)
        if info is None and sid not in self.conversations.owners:
            self.publish_all({"type": "sessions_changed"})
        return worker

    async def resume_interrupted(self) -> list[str]:
        """После перезапуска сервера продолжается прерванная работа двух видов: ходы общих чатов
        (resume_turns) и фоновые субагенты, команды и пробуждения Claude — они погибли вместе со старыми
        процессами CLI. Сессии с такой недавней работой запускаются снова, и агент получает поручение
        продолжить её. Чат, где прервалось и то и другое, получает одно поручение."""
        team = getattr(self, "team", None)

        def scan() -> dict[str, list[dict]]:
            found = {}
            for path in self.agents.root.glob("*.json"):
                if (time.time() - path.stat().st_mtime > RESUME_WINDOW or path.stem in self.workers
                        or (team and team.is_worker(path.stem))):
                    continue
                nodes = [n for n in self.agents._read_nodes(path.stem)
                         if n.get("engine", "claude") == "claude" and n.get("source") not in OWN_SOURCES
                         and n.get("status") in LIVE and (n.get("background") or n.get("kind") == "cron")]
                if nodes:
                    found[path.stem] = nodes
            return found

        # Reserve children before the scan yields: a manual send/stop may consume their plan.
        reserved = {chat.data["agents"][plan["engine"]]["sid"]
                    for chat in self.conversations.chats.values() if (plan := chat.resume_pending)}
        lost = {}
        for sid, nodes in (await asyncio.to_thread(scan)).items():
            try:
                if self.engine_of(sid) != "claude":
                    continue
                self.agents._load(sid)  # активные узлы становятся «Прерван перезапуском»
                for node in nodes:
                    if self.agents.get(sid, node["id"]).get("status") not in TERMINAL:
                        self.agents.upsert(sid, node["id"], status="stopped", action="Прерван перезапуском")
                lost[sid] = nodes
            except Exception:
                log.exception("Сессия %s: не удалось прочитать прерванную работу", sid)
        retries = {}
        resumed = self.resume_turns(lost, retries=retries)
        for sid, nodes in lost.items():
            owner = self.conversations.owners.get(sid)
            if sid in reserved or (owner and (owner.data.get("deleted") or owner.sid in self.limit_waits.items)):
                continue
            try:
                worker = await self._claude_worker(sid, None)
                worker.resume(RECOVER_PROMPT.format(reason=SERVER_RESTARTED, work=interrupted_work(nodes)),
                              RESTART_NOTE)
                resumed.append(sid)
                log.info("Сессия %s: после перезапуска сервера продолжаю прерванную работу (%d)", sid, len(nodes))
            except Exception:
                log.exception("Сессия %s: не удалось продолжить прерванную работу", sid)
        # Busy chats cost no attempt. Retry setup failures with bounded backoff.
        delay = 1
        while not self.shutting_down:
            waiting = [chat for chat in self.conversations.chats.values() if chat.resume_pending
                       and not chat.data.get("deleted") and chat.sid not in self.limit_waits.items]
            if not waiting:
                break
            await asyncio.sleep(delay)
            resumed.extend(self.resume_turns(lost, retries=retries))
            delay = min(delay * 2, 10)
        return resumed

    async def close_worker(self, sid: str) -> None:
        """Остановить воркер сессии и дождаться его закрытия (например, перед сменой папки чата)."""
        worker = self.workers.get(sid)
        if worker is None:
            return
        if getattr(self, "browser", None):
            self.browser.finish(sid)
        if not worker.task.done():
            worker.task.cancel()
            await asyncio.gather(worker.task, return_exceptions=True)

    async def stop(self, sid: str, *, _native: bool = False) -> bool:
        if sid in self.workers:
            self.delegation.interrupt(sid)
            if team := getattr(self, "team", None):
                team.interrupt(sid)
        if getattr(self, "browser", None):
            self.browser.finish(sid)
        if not _native:
            self.limit_waits.cancel(sid)
        chat = self.conversations.get(sid) if not _native else None
        if chat:
            await chat.stop()
            return True
        worker = self.workers.get(sid)
        if worker is None:
            return False
        await worker.stop()
        return True

    def cancel_queued(self, sid: str, item_id: str) -> bool:
        chat = self.conversations.get(sid)
        if chat:
            return chat.cancel_queued(item_id)
        worker = self.workers.get(sid)
        return worker.cancel_queued(item_id) if worker is not None and hasattr(worker, "cancel_queued") else False

    async def send_queued_now(self, sid: str, item_id: str) -> bool:
        chat = self.conversations.get(sid)
        if chat:
            return await chat.send_queued_now(item_id)
        worker = self.workers.get(sid)
        if worker is None or not hasattr(worker, "send_queued_now"):
            return False
        return await worker.send_queued_now(item_id)

    async def compact(self, sid: str, *, _native: bool = False) -> None:
        chat = self.conversations.get(sid) if not _native else None
        if chat:
            if chat.busy:
                raise ValueError("Дождитесь окончания ответа")
            if chat.engine == "api":
                raise ValueError("Сжатие истории недоступно для API-провайдеров")
            if chat.engine != "codex":
                raise ValueError("Для Claude используйте /compact")
            chat.send("/compact", [], [], chat.engine)
            return
        data = self.codex.get(sid)
        if not data or not self.cfg.path_allowed(data.get("cwd")):
            raise ValueError("Чат Codex не найден или папка проекта не разрешена")
        worker = await self._ready_worker(sid)
        if worker is None:
            if not data.get("thread"):
                raise ValueError("Сначала отправьте сообщение в этот чат")
            worker = make_codex_worker(self, sid, data)
            self.workers[sid] = worker
            self.publish(sid, worker.snapshot())
        worker.compact()

    async def capabilities(self, sid: str, cwd: str | None) -> dict:
        """Скиллы и команды, агенты, MCP-серверы и заполненность контекста сессии.
        Если сессия запущена — спрашиваем её клиента, иначе ненадолго подключаемся (без отправки сообщений)."""
        chat = self.conversations.get(sid)
        if chat:
            sid, cwd = chat.ensure_agent(chat.engine), chat.data["cwd"]
        # Папки проекта для проектных скиллов и агентов; у простого чата их нет — только личные.
        skill_folders = list(self.session_skill_folders(sid))
        if self.api.exists(sid):
            worker = self.workers.get(sid)
            data = self.api.get(sid) or {}
            cwd = cwd if chat else data.get("cwd")
            if not self.cfg.path_allowed(cwd):
                raise ValueError("Папка проекта не разрешена")
            catalog = await asyncio.to_thread(skills.api_skills, skill_folders)
            commands = [
                {"name": name, "description": skill["description"], "builtin": False, "aliases": [],
                 "argumentHint": "Codex" if skill["engine"] == "codex" else "Claude"}
                for name, skill in catalog.items()
            ]
            return {"engine": "api", "supports_compact": False, "supports_agents": False, "commands": commands,
                    "agents": [], "mcp": [], "output_style": None,
                    "context": {"categories": [], "total": worker.context if worker else data.get("context"),
                                "max": None, "percentage": None}}
        if self.codex.exists(sid):
            data = self.codex.get(sid) or {}
            cwd = data.get("cwd")
            if not cwd or not self.cfg.path_allowed(cwd):
                raise ValueError("Папка проекта не разрешена")
            worker = self.workers.get(sid)
            context = worker.context if worker else data.get("context")
            context_window = worker.context_window if worker else data.get("context_window")
            account = self.account_for(sid, "codex")
            await asyncio.to_thread(self.accounts.prepare, account)
            return await asyncio.to_thread(codex_capabilities, cwd, context, context_window, account,
                                           skill_folders)
        worker = self.workers.get(sid)
        account = self.account_for(sid, "claude")
        if worker is not None and worker.client is not None and worker.account.id == account.id:
            return _merge_project_caps(await _collect_caps(worker.client), skill_folders)
        info = await asyncio.to_thread(sessinfo.get_session_info, sid)
        cwd = self._session_cwd(info, cwd)
        if not cwd or not self.cfg.path_allowed(cwd):
            raise ValueError("Папка проекта не разрешена")
        await asyncio.to_thread(self.accounts.prepare, account)
        opts = sdk.ClaudeAgentOptions(cwd=cwd, cli_path=cli_binary("claude", self.cfg.cli_path),
                                      setting_sources=["user", "project", "local"],
                                      env=account.sdk_env(), stderr=lambda _: None,
                                      max_buffer_size=MAX_BUFFER,
                                      **({"resume": sid} if info else {}))
        async with sdk.ClaudeSDKClient(options=opts) as client:
            return _merge_project_caps(await _collect_caps(client), skill_folders)

    def resolve(self, sid: str, token: str, choice: str, message: str | None, updated_input: dict | None) -> bool:
        chat = self.conversations.get(sid)
        if chat:
            sid = chat.active_sid
        worker = self.workers.get(sid)
        if worker and worker.resolve(token, choice, message, updated_input):
            return True
        team = getattr(self, "team", None)  # запрос исполнителя, показанный у ведущего
        return bool(team and team.resolve(sid, token, choice, message, updated_input))

    def claude_models(self) -> list[dict]:
        try:
            return json.loads((self.cfg.data_dir / "models.json").read_text("utf-8"))
        except (OSError, ValueError):
            return []

    def models_for(self, account) -> list[dict]:
        if account.engine == "codex":
            return codex_models(account)
        if account.engine == "api":
            return providers.model_list(account)
        return self.claude_models()

    def check_lead(self, value, sid: str | None = None) -> dict:
        """Настройки режима оркестратора, проверенные по моделям аккаунта исполнителя."""
        settings = orchestrator.clean(value)
        if settings is None:
            raise ValueError("Некорректные настройки режима оркестратора")
        engine, account_id = settings["engine"], settings["account"]
        if not settings["on"] or (engine == "api" and not account_id):
            return orchestrator.check(settings, [])  # без аккаунта API check вернёт ошибку
        if account_id:
            account = self.accounts.require_ready(account_id, engine)
        elif sid and self.engine_of(sid) == engine:
            account = self.account_for(sid, engine)  # исполнитель работает на аккаунте чата
        else:
            account = self.accounts.for_engine(engine)
        return orchestrator.check(settings, self.models_for(account))

    async def set_prefs(self, sid: str, model: str | None, mode: str | None, effort: str | None = None,
                        lead: dict | None = None) -> dict:
        """lead — настройки режима оркестратора (orchestrator.py)."""
        chat = getattr(self, "conversations", None)
        chat = chat.get(sid) if chat else None
        if chat:
            sid = chat.ensure_agent(chat.engine)
        if mode is not None and mode not in PERMISSION_MODES:
            raise ValueError("Неизвестный режим разрешений")
        if effort is not None and effort not in EFFORTS:
            raise ValueError("Неизвестный уровень размышления")
        old = self.prefs.get(sid)
        engine = self.engine_of(sid)
        if engine == "codex":
            if mode is not None and mode not in codex_modes():
                raise ValueError("Режим недоступен для Codex: в режиме exec (CODEX_TRANSPORT=exec) нет запросов разрешений. "
                                 "Выберите доступ к проекту, только чтение или полный доступ")
            models = self.models_for(self.account_for(sid, "codex"))
        elif engine == "api":
            models = self.models_for(self.account_for(sid, "api"))
            if effort not in (None, "default"):
                raise ValueError("Уровень размышления для API-провайдеров не настраивается")
        else:
            models = self.claude_models()
            if effort == "ultra":
                raise ValueError("Claude не поддерживает этот уровень размышления")
        if lead is not None:
            lead = self.check_lead(lead, sid)
            if lead["on"] and engine == "codex" and codex_transport() == "exec":
                raise ValueError("Режим оркестратора для Codex работает только через app-server")
        value = model if model is not None else old["model"] or "default"
        selected = next((m for m in models if value in (m.get("value"), m.get("resolvedModel"))), None)
        if model is not None and models and selected is None and not (engine == "api" and model == "default"):
            raise ValueError("Модель недоступна для этого ассистента")
        levels = selected.get("supportedEffortLevels", []) if selected else None
        requested = effort if effort is not None else old["effort"]
        if requested and requested != "default" and levels is not None and requested not in levels:
            if effort is not None:
                raise ValueError("Модель не поддерживает этот уровень размышления")
            effort = "default"
        self.prefs.set(sid, model=model, mode=mode, effort=effort, orchestrator=lead)
        if model is not None or effort is not None:
            self.prefs.remember(sid, engine)
        worker = self.workers.get(sid)
        if worker is not None:
            new = self.prefs.get(sid)
            await worker.apply_prefs(model, mode, effort_changed=new["effort"] != old["effort"]
                                     or orchestrator.active(new.get("orchestrator")) != orchestrator.active(old.get("orchestrator")))
        if lead is not None and chat:  # режим общий для чата: его получают сессии всех движков
            for other in [a["sid"] for a in chat.data["agents"].values() if a["sid"] != sid]:
                before = orchestrator.active(self.prefs.get(other).get("orchestrator"))
                self.prefs.set(other, orchestrator=lead)
                worker = self.workers.get(other)
                if worker is not None and before != orchestrator.active(lead):
                    await worker.apply_prefs(None, None, effort_changed=True)
        prefs = self.prefs.get(sid)
        self.publish(sid, {"type": "prefs", "sid": sid, "prefs": prefs})
        return prefs

    def update_limits(self, pid: str, raw: dict) -> None:
        """Лимиты подписки (5-часовое окно и неделя) — приходят от CLI после каждого запроса."""
        windows = raw.get("unifiedWindows") or {}
        if not windows and raw.get("rateLimitType"):
            windows = {raw["rateLimitType"]: {"utilization": raw.get("utilization"), "resetsAt": raw.get("resetsAt"),
                                              "status": raw.get("status")}}
        if not windows:
            return
        prev = (self.limits_by.get(pid) or {}).get("windows", {})
        self._save_limits(pid, {"windows": {**prev, **windows}, "updated": time.time(),
                                "overage": raw.get("overageStatus"), "status": raw.get("status")})

    def limits_cleared(self, pid: str, cleared: list[str], weekly_resets_at: float | None) -> None:
        """После сброса лимитов: обнуляет шкалы сразу, не дожидаясь следующего ответа CLI."""
        limits = self.limits_by.get(pid)
        if not limits:
            return
        windows = dict(limits.get("windows") or {})
        for key in cleared:
            if key in windows:
                # Неделя продолжается по прежнему расписанию, 5-часовое окно начнётся со следующего запроса.
                resets_at = (weekly_resets_at or windows[key].get("resetsAt")) if key != "five_hour" else None
                windows[key] = {"utilization": 0, "resetsAt": resets_at, "status": "allowed"}
        self._save_limits(pid, {**limits, "windows": windows, "updated": time.time(), "status": "allowed"})

    def _save_limits(self, pid: str, limits: dict) -> None:
        self.limits_by[pid] = limits
        try:
            save_json(self.limits_path, self.limits_by)
        except OSError:
            pass
        self.publish_all({"type": "limits", "engine": "claude", "id": pid, "limits": self.limits_by[pid]})
        self.limit_waits.limits_changed(pid)

    def reload_all(self) -> None:
        """Скиллы и настройки читаются при подключении: просим работающие сессии переподключиться
        после текущего ответа (история и контекст сохраняются)."""
        for w in self.workers.values():
            if not w.closing:
                w.queue.put_nowait(None)

    def worker_done(self, worker: Worker) -> None:
        self.delegation.end_turn(worker.sid)
        if (team := getattr(self, "team", None)) and not team.is_worker(worker.sid):
            team.end_turn(worker.sid)
        if getattr(self, "browser", None):
            self.browser.finish(worker.sid)
        chat = self.conversations.owners.get(worker.sid)
        if chat and chat.active_sid == worker.sid and chat.done and not chat.done.done():
            chat.done.set_exception(RuntimeError("Сессия агента завершилась до окончания ответа"))
        if self.workers.get(worker.sid) is worker:
            del self.workers[worker.sid]
        if self.hooks:
            self.hooks.worker_done(worker.sid)
        self.publish_all({"type": "sessions_changed"})

    def running(self) -> set[str]:
        team = getattr(self, "team", None)
        return ({sid for sid, w in self.workers.items() if w.busy and sid not in self.conversations.owners
                 and not (team and team.is_worker(sid))}
                | {c.sid for c in self.conversations.chats.values() if c.busy})

    def background(self) -> set[str]:
        """Сессии (и их общие чаты), у которых в процессе CLI работают фоновые субагенты, команды
        или ждут пробуждения. Ход уже кончился, но перезапуск сервера оборвал бы эту работу."""
        sids = {sid for sid, w in self.workers.items()
                if not w.closing and (agents := getattr(w, "subagents", None)) and agents.pending()}
        return sids | {chat.sid for sid in sids if (chat := self.conversations.owners.get(sid))}

    async def shutdown(self) -> None:
        self.shutting_down = True
        await self.limit_waits.shutdown()
        await self.delegation.close()
        if team := getattr(self, "team", None):
            await team.close()
        await self.accounts.shutdown()
        tasks = [c.task for c in self.conversations.chats.values() if c.task and not c.task.done()]
        tasks += [c.title_task for c in self.conversations.chats.values()
                  if getattr(c, "title_task", None) and not c.title_task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for w in list(self.workers.values()):
            w.task.cancel()
        await asyncio.gather(*(w.task for w in self.workers.values()), return_exceptions=True)
        self.agents.flush()
