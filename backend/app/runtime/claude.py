"""Claude CLI lifecycle, streaming responses and permission requests for a single session."""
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
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import claude_agent_sdk as sdk

from app import orchestrator
from app.accounts import (
    SYSTEM_DIR,
    cli_binary,
)
from app.chat_files import SERVER as CHAT_SERVER
from app.chat_files import TOOL as CHAT_TOOL
from app.chat_history import SERVER as HISTORY_SERVER
from app.chat_history import TOOL as HISTORY_TOOL
from app.claude_agents import ClaudeAgents
from app.delegation import SERVER as DELEGATION_SERVER
from app.history import result_text
from app.limit_waits import claude_limit
from app.projects import extra_folders
from app.services import addons
from app.team import SERVER as TEAM_SERVER

if TYPE_CHECKING:
    from app.runner import Manager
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
RECOVER_PROMPT = (
    "[WebApp] {reason} Прерванная работа:\n"
    "{work}\n"
    "Проверь, что успели сделать прерванные субагенты и команды, и продолжи с того же места: "
    "субагентов возобнови через SendMessage, команды при необходимости запусти заново. "
    "Пользователю одной фразой скажи, что был перезапуск и работа продолжена."
)
CLI_EXITED = "Процесс Claude Code неожиданно завершился и был перезапущен."
RECOVER_NOTE = "Claude Code неожиданно завершился — перезапускаю и продолжаю прерванную работу"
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
@dataclass
class Perm:
    future: asyncio.Future
    suggestions: list
    item: dict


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
