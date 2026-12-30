"""Живые сессии Claude: очередь сообщений, поток событий подписчикам, разрешения.

Задача выполняется независимо от браузера: подписчики приходят и уходят,
а при подписке получают снимок (история + всё, что произошло в живой сессии).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import claude_agent_sdk as sdk

from . import agent_defs, orchestrator, providers, sessinfo, skills
from .accounts import ENGINES, Accounts, cli_binary, cli_run, remove_managed_directory
from .activity import Activity
from .agent_processes import AgentProcesses
from .agents import OWN_SOURCES, TERMINAL, Registry
from .chat_files import ChatFiles
from .chat_history import ChatHistory
from .claude_agents import LIVE
from .claude_agents import Loader as ClaudeAgentsLoader
from .codex import CodexWorker, SubscriptionLimits, codex_models
from .codex import Store as CodexStore
from .codex import capabilities as codex_capabilities
from .codex_agents import Loader as CodexAgentsLoader
from .codex_app import codex_modes, make_codex_worker
from .codex_app import transport as codex_transport
from .config import PERMISSION_MODES, Config, norm_path
from .conversations import Conversations
from .delegation import Delegation
from .history import convert
from .limit_resets import LimitResets
from .limit_waits import LimitWaits
from .projects import Projects
from .providers import ApiWorker
from .repositories.api_sessions import ApiSessionRepository
from .repositories.limits import LimitRepository
from .repositories.session_preferences import SessionPreferences as Prefs
from .runtime.claude import MAX_BUFFER, RECOVER_PROMPT, Worker, _context_tokens, _size, interrupted_work
from .runtime.claude import PERMISSION_TIMEOUT as PERMISSION_TIMEOUT
from .runtime.events import Conn, SessionEvents
from .services.cli_updates import installed_version
from .services.history_sync import cached_snapshot
from .services.usage import ClaudeUsage
from .team import Team

log = logging.getLogger(__name__)

RESUME_WINDOW = 6 * 3600  # после перезапуска сервера продолжаем только недавнюю работу
SERVER_RESTARTED = "Сервер WebApp перезапускался, и процессы Claude Code завершились вместе с ним."
RESTART_NOTE = "Сервер перезапускался — продолжаю прерванную фоновую работу"


EFFORTS = ("default", "low", "medium", "high", "xhigh", "max", "ultra")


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


class Manager:
    def __init__(self, cfg: Config, env_path=None):
        self.cfg = cfg
        self.prefs = Prefs(cfg)
        self.accounts = Accounts(cfg.data_dir, env_path, getattr(cfg, "cli_path", None))
        self.codex = CodexStore(cfg.data_dir, lambda sid: self.account_for(sid, "codex"),
                                native_allowed=lambda cwd: cfg.path_allowed(cwd)
                                and not sessinfo.is_internal_workspace(cwd, cfg.data_dir))
        self.api = ApiSessionRepository(cfg.data_dir)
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
        self.limit_repository = LimitRepository(cfg.data_dir)
        self.limits_by = self.limit_repository.data
        self.events = SessionEvents()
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
        self.usage = ClaudeUsage(self.limit_repository, lambda msg: self.publish_all(msg),
                                 lambda account: self.limit_waits.limits_changed(account))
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
            self.limit_repository.remove(account_id)
            for chat in self.conversations.chats.values():
                chat.normalize_accounts()
            self.accounts_changed(account)
        finally:
            self.accounts.deleting.discard(account_id)

    # --- подписчики ---
    def connect(self, conn: Conn) -> None:
        self.events.connect(conn)

    def disconnect(self, conn: Conn) -> None:
        self.events.disconnect(conn)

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
        self.events.publish(sid, msg)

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
        self.events.broadcast(msg)

    async def subscribe(self, conn: Conn, sid: str, cwd: str | None = None, *, cache: dict | None = None) -> None:
        """Подписка на снимок. С параметром cache клиент подтверждает известный префикс истории
        (см. services/history_sync): в ответ уходит только суффикс и ссылки на картинки."""
        try:
            chat = self.conversations.get(sid)
        except ValueError as exc:
            if cache is None:
                raise
            self._deny_cache(conn, sid, str(exc))
            return
        if chat:
            if not self.cfg.path_allowed(chat.data["cwd"]):
                if cache is None:
                    raise ValueError("Папка проекта не разрешена")
                self._deny_cache(conn, sid, "Папка проекта не разрешена")
                return
            # Диск читаем до снимка: после него ни одного await — снимок чата, исполнители и подписка
            # попадают в очередь одним шагом, и события хода (например, снятие streaming) не теряются.
            agents_snap = await self.agents.snapshot(sid)
            if chat.data.get("deleted"):  # чат удалили во время чтения исполнителей — клиенту он не уходит
                if cache is None:
                    raise ValueError("Чат удалён")
                self._deny_cache(conn, sid, "Чат удалён")
                return
            snap = chat.snapshot()
            if cache is not None:
                snap = self._cache_view(snap, conn, sid, cache)
            else:
                conn.media.pop(sid, None)
            conn.queue.put_nowait(snap)
            conn.queue.put_nowait(agents_snap)
            self._attach(conn, sid)
            return
        worker = self.workers.get(sid)
        snap = None
        if worker is None and self.codex.exists(sid):
            data = await asyncio.to_thread(self.codex.get, sid) or {}
            if not self.cfg.path_allowed(data.get("cwd")):
                if cache is None:
                    raise ValueError("Папка проекта не разрешена")
                self._deny_cache(conn, sid, "Папка проекта не разрешена")
                return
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
                    if cache is None:
                        raise ValueError("Папка проекта не разрешена")
                    self._deny_cache(conn, sid, "Папка проекта не разрешена")
                    return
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
        if cache is not None:
            snap = self._cache_view(snap, conn, sid, cache)
        else:
            conn.media.pop(sid, None)
        conn.queue.put_nowait(snap)
        conn.queue.put_nowait(agents_snap)
        self._attach(conn, sid)

    def _attach(self, conn: Conn, sid: str) -> None:
        self.events.subscribe(conn, sid)

    def _deny_cache(self, conn: Conn, sid: str, text: str) -> None:
        """Удалённый чат или закрытая папка при подписке с кэшем — cache_denied вместо общего error."""
        self.unsubscribe(conn, sid)  # отказ снимает прежнюю подписку и её media
        conn.queue.put_nowait({"type": "cache_denied", "sid": sid, "text": text})

    @staticmethod
    def _cache_view(snap: dict[str, Any], conn: Conn, sid: str, cache: dict) -> dict[str, Any]:
        suffix, block, media = cached_snapshot(snap.get("items"), cache)
        conn.media[sid] = media
        return {**snap, "items": suffix, "cache": block}

    def unsubscribe(self, conn: Conn, sid: str) -> None:
        self.events.unsubscribe(conn, sid)

    def chat_media(self, conn: Conn, sid: str, key: Any) -> str | None:
        """Исходная строка картинки из снимка текущей подписки этого подключения; иначе null."""
        if not isinstance(key, str) or sid not in conn.subs:
            return None
        return conn.media.get(sid, {}).get(key)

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
        self.usage.update_limits(pid, raw)

    def limits_cleared(self, pid: str, cleared: list[str], weekly_resets_at: float | None) -> None:
        self.usage.limits_cleared(pid, cleared, weekly_resets_at)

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
