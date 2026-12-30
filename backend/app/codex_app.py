"""Сессии Codex поверх `codex app-server` (JSON-RPC по stdio) вместо `codex exec` на каждое сообщение.

Один процесс app-server на воркер: запускается лениво перед первым ходом и живёт, пока жив воркер.
Тред продолжается через thread/resume, ход — turn/start, остановка — turn/interrupt.
Что даёт по сравнению с exec:
  * запросы разрешений (item/*/requestApproval) — карточки permission в ленте, как у Claude;
  * потоковый текст (op "delta");
  * живая лента дочерних тредов (субагентов): их уведомления приходят в то же соединение,
    threadId ≠ основного; элементы кладутся в реестр исполнителей mgr.agents;
  * остановка отдельного субагента: turn/interrupt его активного хода.

Ведущий режима оркестратора сам файлы не правит: песочница read-only, а в bypass — approval untrusted,
и сервер отклоняет fileChange, одобряя команды.

Транспорт выбирается переменной окружения CODEX_TRANSPORT=app|exec (по умолчанию app).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import queue
import re
import secrets
import subprocess
import threading
import time
import tomllib
import uuid
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .accounts import NO_WINDOW, kill_process
from app.services import addons
from . import orchestrator
from .codex import CODEX_HOME, CodexWorker, _codex_cmd, orchestrator_settings, webapp_mcp_args

if TYPE_CHECKING:
    from .runner import Manager

log = logging.getLogger(__name__)

# Сколько ждать завершения хода после turn/interrupt, прежде чем убить процесс app-server.
INTERRUPT_GRACE = 15.0
REQUEST_TIMEOUT = 120.0


def transport() -> str:
    value = os.getenv("CODEX_TRANSPORT", "app").strip().lower()
    return value if value in ("app", "exec") else "app"


def codex_modes() -> tuple[str, ...]:
    """Режимы чата Codex: «Спрашивать» (default) есть только у app-server — exec не умеет запрашивать разрешения."""
    from .codex import CODEX_MODES
    return ("default", *CODEX_MODES) if transport() == "app" else CODEX_MODES


def make_codex_worker(mgr: Manager, sid: str, data: dict) -> CodexWorker:
    """Воркер Codex для выбранного транспорта."""
    if transport() == "exec":
        return CodexWorker(mgr, sid, data)
    return CodexAppWorker(mgr, sid, data)


class AppServerError(RuntimeError):
    pass


class AppServerClosed(AppServerError):
    pass


class AppServer:
    """Процесс `codex app-server`: JSON-RPC по строкам stdin/stdout.

    Чтение и запись — в потоках (как у exec-воркера: не зависим от типа цикла asyncio на Windows),
    сообщения передаются в цикл через call_soon_threadsafe.
    """

    def __init__(self, args: list[str], cwd: str, env: dict[str, str], loop: asyncio.AbstractEventLoop,
                 on_message, on_exit, *, processes=None, sid: str = ""):
        self.loop = loop
        self.on_message, self.on_exit = on_message, on_exit
        self.futures: dict[int, asyncio.Future] = {}
        self.next_id = 0
        self.alive = True
        self._finished = False
        self.stderr: deque[str] = deque(maxlen=40)
        self._out: queue.Queue = queue.Queue()
        self.processes = processes  # журнал процессов агентов
        self.proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=env, creationflags=NO_WINDOW)
        if processes:
            processes.add(self.proc.pid, sid)
        for target in (self._read, self._read_err, self._write, self._wait):
            threading.Thread(target=target, daemon=True, name=f"codex-app-{target.__name__}:{self.proc.pid}").start()

    # --- потоки ---
    def _read(self) -> None:
        try:
            for raw in self.proc.stdout:  # type: ignore[union-attr]
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    self.loop.call_soon_threadsafe(self._dispatch, msg)
        except (OSError, ValueError):
            pass
        finally:
            self._post_closed()

    def _read_err(self) -> None:
        try:
            for raw in self.proc.stderr:  # type: ignore[union-attr]
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    self.stderr.append(line)
        except (OSError, ValueError):
            pass

    def _write(self) -> None:
        while True:
            data = self._out.get()
            if data is None:
                break
            try:
                self.proc.stdin.write(data)  # type: ignore[union-attr]
                self.proc.stdin.flush()  # type: ignore[union-attr]
            except (OSError, ValueError):
                break
        try:
            self.proc.stdin.close()  # type: ignore[union-attr]
        except (OSError, ValueError):
            pass

    def _wait(self) -> None:
        # Конец — по выходу процесса: фоновые процессы Codex могут унаследовать stdout и не дать EOF.
        self.proc.wait()
        if self.processes:
            self.processes.release(self.proc.pid)
        time.sleep(0.5)  # дать читателю дочитать уже записанное
        self._post_closed()

    def _post_closed(self) -> None:
        try:
            self.loop.call_soon_threadsafe(self._closed)
        except RuntimeError:
            pass  # цикл уже закрыт

    # --- в цикле asyncio ---
    def _dispatch(self, msg: dict) -> None:
        if "id" in msg and "method" not in msg:
            fut = self.futures.pop(msg["id"], None)
            if fut is not None and not fut.done():
                if msg.get("error"):
                    err = msg["error"]
                    fut.set_exception(AppServerError(err.get("message") if isinstance(err, dict) else str(err)))
                else:
                    fut.set_result(msg.get("result") or {})
            return
        try:
            self.on_message(msg)
        except Exception:
            log.exception("Codex app-server: обработка сообщения %s", msg.get("method"))

    def _closed(self) -> None:
        if self._finished:
            return
        self._finished, self.alive = True, False
        self._out.put(None)
        exc = AppServerClosed(self.describe_exit())
        for fut in self.futures.values():
            if not fut.done():
                fut.set_exception(exc)
        self.futures.clear()
        self.on_exit(self)

    def describe_exit(self) -> str:
        code = self.proc.poll()
        tail = "\n".join(list(self.stderr)[-12:])
        return "Codex app-server завершился" + (f" с кодом {code}" if code is not None else "") + (f":\n{tail}" if tail else "")

    # --- API ---
    def send(self, msg: dict) -> None:
        if not self.alive:
            raise AppServerClosed(self.describe_exit())
        self._out.put((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))

    async def request(self, method: str, params: dict, timeout: float = REQUEST_TIMEOUT) -> dict:
        self.next_id += 1
        rid = self.next_id
        fut = self.loop.create_future()
        self.futures[rid] = fut
        try:
            self.send({"id": rid, "method": method, "params": params})
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise AppServerError(f"Codex app-server не ответил на {method}") from None
        finally:
            self.futures.pop(rid, None)

    def notify(self, method: str, params: dict | None = None) -> None:
        self.send({"method": method, **({"params": params} if params is not None else {})})

    def respond(self, rid: Any, result: dict | None = None, error: str | None = None) -> None:
        if not self.alive:
            return
        if error is not None:
            self.send({"id": rid, "error": {"code": -32601, "message": error}})
        else:
            self.send({"id": rid, "result": result or {}})

    def kill(self) -> None:
        """Синхронно: гасит дерево процессов (codex.cmd → node → codex.exe)."""
        self.alive = False
        self._out.put(None)
        if self.proc.poll() is None:
            try:
                kill_process(self.proc.pid)
            except (OSError, subprocess.SubprocessError):
                pass
            if self.proc.poll() is None:
                try:
                    self.proc.kill()
                except OSError:
                    pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


# --- ThreadItem (v2, camelCase) → элементы ленты ---

_PS_WRAP = re.compile(r"""^"?[^"]*?(?:powershell|pwsh)(?:\.exe)?"?\s+-Command\s+'(.*)'$""", re.S | re.I)


def _shell_command(cmd: Any) -> str:
    """Команда для показа: без обёртки `"…powershell.exe" -Command '…'`, которую добавляет Codex."""
    text = " ".join(str(x) for x in cmd) if isinstance(cmd, list) else str(cmd or "")
    m = _PS_WRAP.match(text.strip())
    return m.group(1).replace("''", "'") if m else text


def _done(status: Any) -> bool:
    return status not in (None, "inProgress", "in_progress")


_COLLAB_NAMES = {"wait": "Ожидание субагентов", "sendInput": "Сообщение субагенту", "sendMessage": "Сообщение субагенту",
                 "followupTask": "Задача субагенту", "resumeAgent": "Возобновление субагента",
                 "closeAgent": "Закрытие субагента", "interruptAgent": "Прерывание субагента",
                 "listAgents": "Список субагентов"}


def convert_item(it: dict) -> dict | None:
    """ThreadItem app-server → элемент ленты (без id). Тот же вид, что у exec-воркера."""
    t = it.get("type")
    if t == "agentMessage":
        return {"kind": "text", "text": it.get("text") or ""}
    if t == "reasoning":
        parts = [x for x in it.get("summary") or [] if isinstance(x, str) and x.strip()]
        return {"kind": "thinking", "text": "\n\n".join(parts)}
    if t == "commandExecution":
        res = None
        if _done(it.get("status")):
            res = {"text": it.get("aggregatedOutput") or "",
                   "is_error": it.get("status") in ("failed", "declined") or (it.get("exitCode") or 0) != 0}
            if it.get("status") == "declined" and not res["text"]:
                res["text"] = "Отклонено"
        return {"kind": "tool", "name": "Shell", "input": {"command": _shell_command(it.get("command"))}, "result": res}
    if t == "fileChange":
        changes = []
        for c in it.get("changes") or []:
            if not isinstance(c, dict):
                continue
            kind = c.get("kind")
            changes.append({"path": c.get("path", ""), "kind": kind.get("type", "") if isinstance(kind, dict) else kind or "",
                            "diff": c.get("diff") or ""})
        text = "\n".join(f"{c['kind']} {c['path']}" for c in changes)
        res = None
        if _done(it.get("status")):
            res = {"text": text if it.get("status") != "declined" else "Отклонено",
                   "is_error": it.get("status") in ("failed", "declined")}
        return {"kind": "tool", "name": "Изменение файлов",
                "input": {"file_path": changes[0]["path"] if len(changes) == 1 else f"{len(changes)} файлов",
                          "changes": changes}, "result": res}
    if t == "mcpToolCall":
        res = None
        if _done(it.get("status")):
            r = it.get("result") or {}
            content = r.get("content") if isinstance(r, dict) else None
            text = "\n".join(c.get("text", "") for c in content or [] if isinstance(c, dict))
            err = it.get("error")
            res = {"text": (err.get("message") if isinstance(err, dict) else None) or text,
                   "is_error": bool(err) or it.get("status") == "failed"}
        args = it.get("arguments")
        return {"kind": "tool", "name": f"mcp__{it.get('server')}__{it.get('tool')}",
                "input": args if isinstance(args, dict) else {}, "result": res}
    if t == "dynamicToolCall":
        res = None
        if _done(it.get("status")):
            text = "\n".join(c.get("text", "") for c in it.get("contentItems") or [] if isinstance(c, dict))
            res = {"text": text, "is_error": it.get("success") is False}
        args = it.get("arguments")
        return {"kind": "tool", "name": it.get("tool") or "tool", "input": args if isinstance(args, dict) else {}, "result": res}
    if t == "webSearch":
        return {"kind": "tool", "name": "WebSearch", "input": {"query": it.get("query") or ""},
                "result": {"text": "", "is_error": False} if it.get("query") else None}
    if t == "collabAgentToolCall":
        tool = it.get("tool")
        if tool == "spawnAgent":
            return None  # карточку субагента даёт subAgentActivity started
        res = None
        if _done(it.get("status")):
            states = it.get("agentsStates") or {}
            text = "\n".join(f"{(s or {}).get('status', '')}: {(s or {}).get('message') or ''}".strip()
                             for s in states.values())
            res = {"text": text, "is_error": it.get("status") == "failed"}
        inp: dict = {"agents": it.get("receiverThreadIds") or []}
        if it.get("prompt"):
            inp["prompt"] = it["prompt"]
        return {"kind": "tool", "name": _COLLAB_NAMES.get(tool, f"Субагенты: {tool}"), "input": inp, "result": res}
    if t == "imageView":
        return {"kind": "tool", "name": "Read", "input": {"file_path": it.get("path") or ""},
                "result": {"text": "", "is_error": False}}
    if t == "contextCompaction":
        return {"kind": "note", "text": "Контекст Codex сжат"} if _done(it.get("status", "completed")) else None
    return None


def _snake_usage(u: dict | None) -> dict | None:
    if not isinstance(u, dict):
        return None
    return {"input_tokens": u.get("inputTokens"), "cached_input_tokens": u.get("cachedInputTokens"),
            "output_tokens": u.get("outputTokens"), "reasoning_output_tokens": u.get("reasoningOutputTokens"),
            "total_tokens": u.get("totalTokens")}


def _window_name(minutes) -> str | None:
    if not isinstance(minutes, int) or minutes <= 0:
        return None
    return "Неделя" if minutes == 10080 else f"{minutes // 60} ч" if minutes % 60 == 0 else f"{minutes} мин"


@dataclass
class _Perm:
    future: asyncio.Future
    rid: Any
    thread: str | None
    item: dict


class CodexAppWorker(CodexWorker):
    """CodexWorker, у которого ход идёт через постоянный процесс `codex app-server`."""

    def __init__(self, mgr: Manager, sid: str, data: dict):
        self.server: AppServer | None = None
        self.server_account: str | None = None
        self.loaded_thread: str | None = None
        self.turn_id = uuid.uuid4().hex[:12]
        self.main_turn: str | None = None        # активный ход основного треда (id app-server)
        self._in_turn = False                    # идёт _turn/_compact
        self._turn_future: asyncio.Future | None = None
        self._expect: str | None = None          # id хода, конца которого ждёт _turn
        self._auto = False                       # ход основного треда, который начал сам Codex
        self._stop_at: float | None = None
        self.perms: dict[str, _Perm] = {}
        self.perm_by_rid: dict[Any, str] = {}
        self.child_turns: dict[str, str] = {}    # тред субагента → его активный ход
        self.child_text: dict[str, str] = {}     # последний ответ субагента (итог)
        self.child_depth: dict[str, int] = {}
        self.raw: dict[str, dict] = {}           # последние ThreadItem по id (для запросов разрешений)
        self._reasoning_part: dict[str, int] = {}
        self._child_dirty: dict[tuple[str, str], dict] = {}
        self._child_flush: asyncio.TimerHandle | None = None
        self.usage_total: dict | None = None
        self._usage_base: dict | None = None
        self.live_limits: dict | None = None
        self._tasks: set[asyncio.Task] = set()
        super().__init__(mgr, sid, data)

    # --- жизненный цикл ---
    async def _main(self) -> None:
        try:
            await super()._main()
        finally:
            await self._shutdown()

    async def _shutdown(self) -> None:
        self._deny_all("Сессия закрыта")
        server, self.server = self.server, None
        if server is not None:
            try:
                await asyncio.to_thread(server.kill)
            except Exception:
                log.exception("Codex %s: не удалось остановить app-server", self.sid)
        tracker = getattr(self, "tracker", None)
        if tracker is not None:
            try:
                await asyncio.to_thread(tracker.finish, True, True)
            except TypeError:
                await asyncio.to_thread(tracker.finish, True)
            except Exception:
                log.exception("Codex %s: трекер субагентов", self.sid)
        self._close_children("stopped")

    def _config_args(self) -> list[str]:
        return webapp_mcp_args(self.mgr, self.sid) + addons.codex_mcp()[0]

    async def _ensure_server(self) -> AppServer:
        # После установки или настройки аддона app-server перезапускается, чтобы подхватить его MCP.
        # Так же и при смене роли ведущего: набор мостов задаётся аргументами запуска.
        if (self.server is not None and self.server.alive and self.server_account == self.account.id
                and (self.child_turns or (getattr(self, "server_addons", 0) == addons.generation
                                          and getattr(self, "server_lead", False) == self._lead()))):
            return self.server
        if self.server is not None:
            old, self.server = self.server, None
            await asyncio.to_thread(old.kill)
        lead = self._lead()
        args = _codex_cmd(self.account) + self._config_args() + ["app-server"]
        try:
            server = AppServer(args, self.cwd, {**self.account.process_env(), **addons.codex_mcp()[1]}, asyncio.get_running_loop(),
                               self._on_message, self._on_exit, processes=getattr(self.mgr, "processes", None), sid=self.sid)
        except OSError as e:
            raise RuntimeError(f"Не удалось запустить Codex app-server: {e}") from e
        try:
            await server.request("initialize", {"clientInfo": {"name": "claude_web", "version": "1.0"},
                                                "capabilities": {"experimentalApi": True}}, timeout=60)
            server.notify("initialized")
        except AppServerError as e:
            await asyncio.to_thread(server.kill)
            raise RuntimeError(f"Codex app-server не запустился: {e}") from None
        self.server, self.server_account, self.loaded_thread = server, self.account.id, None
        self.server_addons, self.server_lead = addons.generation, lead
        return server

    def _on_exit(self, server: AppServer) -> None:
        if server is not self.server:
            return
        self.server, self.loaded_thread = None, None
        log.warning("Codex %s: %s", self.sid, server.describe_exit())
        self._deny_all("Codex app-server завершился")
        self.child_turns.clear()
        self._close_children("stopped" if self.stopped else "failed")
        fut = self._turn_future
        if fut is not None and not fut.done():
            fut.set_exception(AppServerClosed(server.describe_exit()))
        if self._auto:
            self._end_auto(None)

    # --- настройки ---
    def _lead(self) -> bool:
        return bool(orchestrator.active(orchestrator_settings(self.mgr, self.sid)))

    def _settings(self) -> dict:
        prefs = self.mgr.prefs.get(self.sid)
        config: dict = {}
        try:
            config = tomllib.loads(((self.account.home if self.account else CODEX_HOME) / "config.toml").read_text("utf-8"))
        except (OSError, ValueError):
            pass
        mode = prefs["mode"]
        unattended = bool(self.data.get("job_id"))  # задание по расписанию: спросить некого
        lead = mode != "plan" and self._lead()
        if mode == "plan":
            sandbox, policy = "read-only", {"type": "readOnly", "networkAccess": False}
            approval = "never"
        elif mode in ("default", "acceptEdits"):
            network = bool((config.get("sandbox_workspace_write") or {}).get("network_access", False))
            sandbox = "workspace-write"
            policy = {"type": "workspaceWrite", "writableRoots": [], "networkAccess": network,
                      "excludeTmpdirEnvVar": False, "excludeSlashTmp": False}
            approval = "never" if unattended else "untrusted" if mode == "default" else "on-request"
            if lead:
                sandbox, policy = "read-only", {"type": "readOnly", "networkAccess": network}
        else:
            sandbox, policy, approval = "danger-full-access", {"type": "dangerFullAccess"}, "never"
            if lead:
                approval = "untrusted"  # Codex спрашивает о каждой правке и команде: правки отклоняем
        model = prefs["model"] if prefs["model"] and prefs["model"] != "default" else config.get("model")
        effort = prefs["effort"] or config.get("model_reasoning_effort") or "medium"
        return {"mode": mode, "sandbox": sandbox, "policy": policy, "approval": approval, "model": model, "effort": effort}

    async def _ensure_thread(self, server: AppServer, s: dict) -> str:
        thread = self.data.get("thread")
        common: dict = {"cwd": self.cwd, "approvalPolicy": s["approval"], "sandbox": s["sandbox"],
                        "config": {"model_reasoning_effort": s["effort"]}}
        if s["model"]:
            common["model"] = s["model"]
        if thread:
            if self.loaded_thread != thread:
                await server.request("thread/resume", {"threadId": thread, **common, "excludeTurns": True})
                self.loaded_thread = thread
            return thread
        r = await server.request("thread/start", common)
        thread = (r.get("thread") or {}).get("id")
        if not thread:
            raise RuntimeError("Codex app-server не вернул id треда")
        self.data["thread"] = thread
        self.loaded_thread = thread
        self._save()
        return thread

    async def apply_prefs(self, model: str | None, mode: str | None, effort_changed: bool = False) -> None:
        return None  # модель, усилие, песочница и политика передаются в каждом turn/start

    # --- ход ---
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
        self._stop_at = None
        self.turn_id = uuid.uuid4().hex[:12]
        s = self._settings()
        server = await self._ensure_server()
        thread = await self._ensure_thread(server, s)
        loop = asyncio.get_running_loop()
        fut = self._turn_future = loop.create_future()
        self._in_turn, self._expect = True, None
        self._usage_base = self.usage_total
        inputs: list[dict] = [{"type": "text", "text": text, "text_elements": []}]
        inputs += [{"type": "localImage", "path": p} for p in paths]
        params: dict = {"threadId": thread, "input": inputs, "cwd": self.cwd, "approvalPolicy": s["approval"],
                        "sandboxPolicy": s["policy"], "effort": s["effort"]}
        if s["model"]:
            params["model"] = s["model"]
        settings = orchestrator_settings(self.mgr, self.sid)
        if settings is not None:
            # Неизменившийся текст Codex сам не повторяет, а новый добавляет и в начатый тред.
            value = (orchestrator.lead_prompt("codex", settings) if orchestrator.active(settings)
                     else orchestrator.LEAD_OFF)
            params["additionalContext"] = {"omnex_orchestrator": {"kind": "application", "value": value}}
        turn: dict | None = None
        try:
            try:
                r = await server.request("turn/start", params)
            except AppServerError as e:
                raise RuntimeError(f"Codex не начал ход: {e}") from None
            tid = (r.get("turn") or {}).get("id")
            self._expect = tid
            if tid and self.main_turn != tid:
                self.main_turn = tid
            self._auto = False  # если ход уже шёл (начал сам Codex), сообщение добавилось в него
            if self.stopped:
                await self._interrupt_all()
            try:
                turn = await self._wait_turn(fut)
            except AppServerClosed as e:
                if not self.stopped:
                    self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": f"Ход прерван. {e}"})
        finally:
            self._in_turn = False
            self._turn_future = None
        if turn is not None:
            self._turn_result(turn)
        await self._after_turn()

    async def _wait_turn(self, fut: asyncio.Future) -> dict:
        last_poll = 0.0
        while True:
            done, _ = await asyncio.wait({fut}, timeout=2)
            if done:
                return fut.result()
            if self.stopped and self._stop_at and time.monotonic() - self._stop_at > INTERRUPT_GRACE:
                # turn/interrupt не сработал: гасим процесс, ход завершится через _on_exit.
                server = self.server
                if server is not None:
                    log.warning("Codex %s: ход не прервался за %.0f с, останавливаю app-server", self.sid, INTERRUPT_GRACE)
                    await asyncio.to_thread(server.kill)
                    server._closed()  # не ждём поток ожидания процесса
                self._stop_at = None
            if time.monotonic() - last_poll >= 2:
                await self._poll()
                last_poll = time.monotonic()

    async def _poll(self) -> None:
        tracker = getattr(self, "tracker", None)
        if tracker is not None and self.data.get("thread"):
            try:
                await asyncio.to_thread(tracker.poll)
            except Exception:
                log.exception("Codex %s: опрос субагентов", self.sid)
        if self.data.get("thread"):
            await asyncio.to_thread(self._refresh_context)
            self._sample_quota()
            self._emit({"op": "state", **self.state()})

    async def _after_turn(self) -> None:
        tracker = getattr(self, "tracker", None)
        if tracker is not None:
            try:
                # Процесс app-server живёт дальше — фоновые субагенты не закрываем.
                await asyncio.to_thread(tracker.finish, self.stopped, False)
            except TypeError:
                await asyncio.to_thread(tracker.poll)
            except Exception:
                log.exception("Codex %s: трекер субагентов", self.sid)
        await asyncio.to_thread(self._refresh_context)
        self._sample_quota()
        self._emit({"op": "state", **self.state()})

    def _refresh_context(self) -> None:
        super()._refresh_context()
        if getattr(self, "rate_limits", None) is None and self.live_limits:
            self.rate_limits = self.live_limits

    def _turn_result(self, turn: dict) -> None:
        status = turn.get("status")
        if status == "failed":
            self._add_error((turn.get("error") or {}).get("message") or "Ход не удался")
            return
        if status == "interrupted":
            if not self.stopped:
                self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": "Ход Codex прерван"})
            return
        usage = {}
        total, base = self.usage_total or {}, self._usage_base or {}
        for key, src in (("input_tokens", "inputTokens"), ("output_tokens", "outputTokens"),
                         ("cache_read_input_tokens", "cachedInputTokens")):
            if total.get(src) is not None:
                usage[key] = total[src] - (base.get(src) or 0)
        self._add({"kind": "result", "id": f"res:{uuid.uuid4().hex}",
                   "duration_ms": turn.get("durationMs") or int((time.time() - self.started_turn) * 1000),
                   "num_turns": 1, "is_error": False, "subtype": "success", "errors": None,
                   "usage": usage or {"input_tokens": None, "output_tokens": None, "cache_read_input_tokens": None}})
        self._emit({"op": "state", **self.state()})

    # --- ход, который начал сам Codex (например, после фонового субагента) ---
    def _start_auto(self) -> None:
        self._auto = True
        self.turn_id = uuid.uuid4().hex[:12]
        self._usage_base = self.usage_total
        if not self.busy:
            self._set_busy(True)

    def _end_auto(self, turn: dict | None) -> None:
        self._auto = False
        if turn is not None:
            self._turn_result(turn)
        for it in self.items:
            if it.get("streaming"):
                self._patch(it["id"], streaming=False)
        self._save()
        if self.busy and not self._in_turn and self.queue.empty():
            self._set_busy(False)

    # --- сжатие ---
    async def _compact(self) -> None:
        self._add({"kind": "note", "id": f"note:{uuid.uuid4().hex}", "text": "Сжимаю контекст Codex…"})
        self.stopped = False
        self._stop_at = None
        self.turn_id = uuid.uuid4().hex[:12]
        server = await self._ensure_server()
        thread = await self._ensure_thread(server, self._settings())
        fut = self._turn_future = asyncio.get_running_loop().create_future()
        self._in_turn, self._expect = True, None
        try:
            await server.request("thread/compact/start", {"threadId": thread})
            turn = await self._wait_turn(fut)
        except AppServerError as e:
            raise RuntimeError(f"Сжатие Codex не удалось: {e}") from None
        finally:
            self._in_turn = False
            self._turn_future = None
        if turn.get("status") == "interrupted" or self.stopped:
            return
        if turn.get("status") != "completed":
            raise RuntimeError((turn.get("error") or {}).get("message") or "Сжатие прервано")
        self.context = None
        self.context_usage = None
        self._add({"kind": "note", "id": f"note:{uuid.uuid4().hex}",
                   "text": "Контекст Codex сжат. Размер обновится после следующего ответа."})

    # --- уведомления ---
    def _on_message(self, msg: dict) -> None:
        method = msg.get("method") or ""
        params = msg.get("params") or {}
        if "id" in msg:
            task = asyncio.create_task(self._server_request(msg["id"], method, params))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            return
        if method == "account/rateLimits/updated":
            self._limits(params.get("rateLimits") or {})
            return
        if method == "serverRequest/resolved":
            token = self.perm_by_rid.get(params.get("requestId"))
            if token:
                self._finish_perm(token, "deny", "Запрос снят Codex")
            return
        thread = params.get("threadId")
        main = self.data.get("thread")
        if not thread or not main:
            return
        if thread == main:
            self._main_event(method, params)
        else:
            self._child_event(thread, method, params)

    def _limits(self, snap: dict) -> None:
        if snap.get("limitId") not in (None, "codex"):
            return
        windows = {}
        for key in ("primary", "secondary"):
            w = snap.get(key) or {}
            used = w.get("usedPercent")
            if isinstance(used, (int, float)) and 0 <= used <= 100:
                windows[key] = {"utilization": used / 100, "resetsAt": w.get("resetsAt"),
                                "name": _window_name(w.get("windowDurationMins"))}
        if windows:
            self.live_limits = self.rate_limits = windows

    def _main_event(self, method: str, p: dict) -> None:
        if method == "turn/started":
            tid = (p.get("turn") or {}).get("id")
            self.main_turn = tid
            if self._in_turn:
                if self._expect is None:
                    self._expect = tid
            elif not self._auto:
                self._start_auto()
            return
        if method == "turn/completed":
            turn = p.get("turn") or {}
            tid = turn.get("id")
            if tid == self.main_turn:
                self.main_turn = None
            fut = self._turn_future
            if self._in_turn and fut is not None and not fut.done() and (self._expect in (None, tid)):
                fut.set_result(turn)
            elif self._auto:
                self._end_auto(turn)
            return
        if method == "thread/tokenUsage/updated":
            usage = p.get("tokenUsage") or {}
            self.usage_total = usage.get("total") or self.usage_total
            last = usage.get("last") or {}
            if isinstance(last.get("totalTokens"), int):
                self.context = last["totalTokens"]
                self.context_usage = _snake_usage(last)
                if usage.get("modelContextWindow"):
                    self.context_window = usage["modelContextWindow"]
                self._emit({"op": "state", **self.state()})
            return
        if method == "error":
            if p.get("willRetry"):
                return
            err = p.get("error") or {}
            if p.get("turnId") == self.main_turn or self._in_turn:
                self._add_error(err.get("message") or "ошибка")
            return
        if method == "turn/plan/updated":
            if p.get("turnId") != self.main_turn:
                return
            status = {"inProgress": "in_progress", "completed": "completed"}
            todos = [{"content": s.get("step", ""), "status": status.get(s.get("status"), "pending")} for s in p.get("plan") or []]
            iid = f"cx:{self.turn_id}:plan"
            if iid in self.index:
                self._patch(iid, input={"todos": todos})
            else:
                self._add({"kind": "tool", "id": iid, "name": "TodoWrite", "input": {"todos": todos},
                           "result": {"text": "", "is_error": False}})
            return
        if p.get("turnId") != self.main_turn or self.main_turn is None:
            return  # события чужого хода (например, повтор истории при resume)
        if method in ("item/started", "item/completed"):
            item = p.get("item") or {}
            if item.get("id"):
                self.raw[item["id"]] = item
            if item.get("type") == "subAgentActivity":
                self._activity(self.data["thread"], item, method == "item/completed")
                return
            self._main_item(item, method == "item/completed")
        elif method == "item/agentMessage/delta":
            self._main_delta("text", p.get("itemId"), p.get("delta") or "")
        elif method == "item/reasoning/summaryTextDelta":
            delta = p.get("delta") or ""
            iid, idx = p.get("itemId"), p.get("summaryIndex") or 0
            if iid and self._reasoning_part.get(iid, idx) != idx and delta:
                delta = "\n\n" + delta
            if iid:
                self._reasoning_part[iid] = idx
            self._main_delta("thinking", iid, delta)

    def _main_item(self, item: dict, done: bool) -> None:
        conv = convert_item(item)
        if conv is None:
            return
        iid = f"cx:{self.turn_id}:{item.get('id')}"
        if conv["kind"] in ("text", "thinking"):
            if iid in self.index:
                cur = self.index[iid]
                text = conv["text"] or cur.get("text", "")
                if text != cur.get("text") or cur.get("streaming") != (not done):
                    self._patch(iid, text=text, streaming=not done)
            elif conv["text"].strip():
                self._add({**conv, "id": iid, "streaming": not done})
            return
        if conv["kind"] == "note":
            if done and iid not in self.index and not self.compacting:
                self._add({**conv, "id": iid})
            return
        if iid in self.index:
            self._patch(iid, input=conv["input"], result=conv["result"], streaming=not done)
        else:
            self._add({**conv, "id": iid, "streaming": not done})

    def _main_delta(self, kind: str, item_id: str | None, delta: str) -> None:
        if not item_id or not delta:
            return
        iid = f"cx:{self.turn_id}:{item_id}"
        item = self.index.get(iid)
        if item is None:
            self._add({"kind": kind, "id": iid, "text": delta, "streaming": True})
            return
        item["text"] = (item.get("text") or "") + delta
        self._emit({"op": "delta", "id": iid, "text": delta})

    # --- субагенты ---
    def _reg(self):
        return getattr(self.mgr, "agents", None)

    def _activity(self, parent: str, item: dict, done: bool) -> None:
        """subAgentActivity в треде parent: запуск, сообщение, прерывание, завершение субагента."""
        child, kind = item.get("agentThreadId"), item.get("kind")
        if not child or not done:
            return
        reg = self._reg()
        path = item.get("agentPath") or ""
        name = path.rsplit("/", 1)[-1] or "субагент"
        top = parent == self.data.get("thread")
        if kind == "started":
            self.child_depth[child] = 1 if top else self.child_depth.get(parent, 1) + 1
            card = f"cx:{self.turn_id}:{item.get('id')}" if top else None
            if card and card not in self.index:
                self._add({"kind": "tool", "id": card, "name": "Agent", "result": None,
                           "input": {"subagent_type": name, "description": path, "engine": "codex", "thread": child}})
            tracker = getattr(self, "tracker", None)
            if card and tracker is not None and isinstance(getattr(tracker, "cards", None), dict):
                tracker.cards.setdefault(child, card)
            if reg is not None:
                fields = {"engine": "codex", "kind": "agent", "parent": None if top else parent, "name": name,
                          "description": path, "agent_id": child, "model": item.get("model"), "status": "running",
                          "action": "Получает задачу", "zone": "meeting", "background": True, "can_stop": True,
                          "depth": self.child_depth[child]}
                if card:
                    fields["tool_use_id"] = card
                reg.upsert(self.sid, child, **fields)
        elif kind == "completed":
            self._child_done(child, "completed")
        elif kind == "interrupted":
            self._child_done(child, "stopped")
        elif kind == "interacted" and reg is not None and reg.get(self.sid, child) is not None:
            reg.upsert(self.sid, child, status="running", action="Получил сообщение", zone="meeting",
                       can_stop=child in self.child_turns)

    def _ensure_node(self, thread: str) -> dict | None:
        reg = self._reg()
        if reg is None:
            return None
        node = reg.get(self.sid, thread)
        if node is None:
            node = reg.upsert(self.sid, thread, engine="codex", kind="agent", agent_id=thread, name="субагент",
                              status="running", background=True, depth=self.child_depth.get(thread, 1))
        return node

    def _child_done(self, child: str, status: str) -> None:
        reg = self._reg()
        summary = self.child_text.get(child)
        if reg is not None and reg.get(self.sid, child) is not None:
            fields: dict = {"status": status, "can_stop": False}
            if summary:
                fields["summary"] = summary
            reg.upsert(self.sid, child, **fields)
        tracker = getattr(self, "tracker", None)
        card = (getattr(tracker, "cards", None) or {}).get(child) if tracker is not None else None
        if card and card in self.index and (self.index[card].get("result") is None or summary):
            self._patch(card, result={"text": summary or ("Остановлен" if status == "stopped" else "Готово"),
                                      "is_error": status == "failed"})

    def _close_children(self, status: str) -> None:
        reg = self._reg()
        if reg is None:
            return
        try:
            for node in reg.active(self.sid):
                if node.get("engine") == "codex" and node.get("source") not in ("delegation", "team"):
                    reg.upsert(self.sid, node["id"], status=status, can_stop=False)
        except Exception:
            log.exception("Codex %s: закрытие субагентов", self.sid)

    def _child_event(self, thread: str, method: str, p: dict) -> None:
        reg = self._reg()
        if method == "turn/started":
            tid = (p.get("turn") or {}).get("id")
            if tid:
                self.child_turns[thread] = tid
            if reg is not None:
                self._ensure_node(thread)
                reg.upsert(self.sid, thread, status="running", can_stop=True)
            return
        if method == "turn/completed":
            turn = p.get("turn") or {}
            if self.child_turns.get(thread) == turn.get("id"):
                self.child_turns.pop(thread, None)
            self._flush_children()
            status = {"completed": "completed", "interrupted": "stopped", "failed": "failed"}.get(turn.get("status"))
            if status == "failed" and reg is not None:
                msg = (turn.get("error") or {}).get("message") or "Ход субагента не удался"
                reg.add_item(self.sid, thread, {"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": msg})
            if status:
                self._child_done(thread, status)
            return
        if reg is None:
            return
        if method == "thread/tokenUsage/updated":
            total = ((p.get("tokenUsage") or {}).get("total") or {}).get("totalTokens")
            node = reg.get(self.sid, thread)
            if node is not None and isinstance(total, int):
                usage = dict(node.get("usage") or {})
                usage["total_tokens"] = total
                reg.upsert(self.sid, thread, usage=usage)
            return
        if method == "error" and not p.get("willRetry"):
            err = p.get("error") or {}
            reg.add_item(self.sid, thread, {"kind": "error", "id": f"err:{uuid.uuid4().hex}",
                                            "text": f"Codex: {err.get('message') or 'ошибка'}"})
            return
        if method in ("item/started", "item/completed"):
            item = p.get("item") or {}
            iid = item.get("id")
            if not iid:
                return
            self.raw[iid] = item
            done = method == "item/completed"
            if item.get("type") == "subAgentActivity":
                self._activity(thread, item, done)
                return
            conv = convert_item(item)
            if conv is None:
                return
            if conv["kind"] == "text" and done and conv["text"].strip():
                self.child_text[thread] = conv["text"]
            self._child_dirty.pop((thread, iid), None)
            existing = reg.index.get((self.sid, thread), {}).get(iid) if hasattr(reg, "index") else None
            if conv["kind"] in ("text", "thinking") and not conv["text"].strip():
                if existing is None:
                    return
                conv["text"] = existing.get("text") or ""
            reg.add_item(self.sid, thread, {**conv, "id": iid, "streaming": not done})
            if conv["kind"] == "tool" and not done:
                self._node_action(thread, conv["name"], conv["input"])
            elif conv["kind"] == "text" and not done:
                reg.upsert(self.sid, thread, action="Пишет ответ", zone="desk", detail="")
        elif method in ("item/agentMessage/delta", "item/reasoning/summaryTextDelta"):
            iid, delta = p.get("itemId"), p.get("delta") or ""
            if not iid or not delta:
                return
            key = (thread, iid)
            pending = self._child_dirty.get(key)
            if pending is None:
                existing = reg.index.get((self.sid, thread), {}).get(iid) if hasattr(reg, "index") else None
                pending = self._child_dirty[key] = {
                    "kind": "text" if method == "item/agentMessage/delta" else "thinking",
                    "text": (existing or {}).get("text") or ""}
            pending["text"] += delta
            if self._child_flush is None:
                self._child_flush = asyncio.get_running_loop().call_later(0.3, self._flush_children)

    def _flush_children(self) -> None:
        if self._child_flush is not None:
            self._child_flush.cancel()
            self._child_flush = None
        reg = self._reg()
        dirty, self._child_dirty = self._child_dirty, {}
        if reg is None:
            return
        for (thread, iid), item in dirty.items():
            existing = reg.index.get((self.sid, thread), {}).get(iid) if hasattr(reg, "index") else None
            if existing is None:
                reg.add_item(self.sid, thread, {"kind": item["kind"], "id": iid, "text": item["text"], "streaming": True})
            else:
                reg.patch_item(self.sid, thread, iid, text=item["text"])

    def _node_action(self, thread: str, name: str, inp: dict) -> None:
        reg = self._reg()
        if reg is None or reg.get(self.sid, thread) is None:
            return
        try:
            from .activity import detail_of, zone_of
            zone, action = zone_of(name)
            reg.upsert(self.sid, thread, action=action, zone=zone, detail=detail_of(name, inp))
        except Exception:
            log.exception("Codex %s: действие субагента", self.sid)

    async def stop_agent(self, node: dict) -> None:
        """Прерывает текущий ход дочернего треда (субагента)."""
        thread = node.get("id")
        turn = self.child_turns.get(thread)
        server = self.server
        if server is None or not server.alive:
            raise ValueError("Процесс Codex не запущен")
        if not turn:
            raise ValueError("Субагент сейчас ничего не выполняет")
        for token, perm in list(self.perms.items()):
            if perm.thread == thread:
                self._finish_perm(token, "deny", "Субагент остановлен")
        try:
            await server.request("turn/interrupt", {"threadId": thread, "turnId": turn}, timeout=30)
        except AppServerError as e:
            raise ValueError(f"Codex не прервал субагента: {e}") from None
        reg = self._reg()
        if reg is not None:
            reg.upsert(self.sid, thread, status="stopped", can_stop=False)

    # --- остановка ---
    async def stop(self) -> None:
        if getattr(self.mgr, "browser", None):
            self.mgr.browser.finish(self.sid)
        self._cancel_queue()
        self._emit({"op": "state", **self.state()})
        if not self.busy:
            self.compacting = False
            return
        await self.interrupt()

    async def interrupt(self) -> None:
        if not self.busy:
            return
        if getattr(self.mgr, "browser", None):
            self.mgr.browser.finish(self.sid)
        self.stopped = True
        self._stop_at = time.monotonic()
        self._deny_all("Пользователь остановил выполнение")
        self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": "Остановлено пользователем"})
        await self._interrupt_all()

    async def _interrupt_all(self) -> None:
        server = self.server
        if server is None or not server.alive:
            return
        targets = [(t, turn) for t, turn in self.child_turns.items()]
        if self.main_turn and self.data.get("thread"):
            targets.insert(0, (self.data["thread"], self.main_turn))
        for thread, turn in targets:
            try:
                await server.request("turn/interrupt", {"threadId": thread, "turnId": turn}, timeout=30)
            except AppServerError as e:
                log.info("Codex %s: turn/interrupt %s: %s", self.sid, thread, e)

    # --- разрешения ---
    async def _server_request(self, rid: Any, method: str, p: dict) -> None:
        server = self.server
        if server is None:
            return
        try:
            if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval",
                          "item/permissions/requestApproval", "mcpServer/elicitation/request"):
                server.respond(rid, await self._approval(rid, method, p))
            elif method == "item/tool/requestUserInput":
                questions = [q.get("question") or q.get("header") or "" for q in p.get("questions") or []]
                self._add({"kind": "note", "id": f"note:{uuid.uuid4().hex}",
                           "text": "Codex задал вопрос, на который WebApp пока не умеет отвечать:\n" + "\n".join(questions)})
                server.respond(rid, {"answers": {}})
            else:
                server.respond(rid, error=f"WebApp не поддерживает {method}")
        except AppServerError:
            pass
        except Exception:
            log.exception("Codex %s: запрос %s", self.sid, method)
            try:
                server.respond(rid, error="Внутренняя ошибка WebApp")
            except AppServerError:
                pass

    async def _approval(self, rid: Any, method: str, p: dict) -> dict:
        s = self._settings()
        thread = p.get("threadId")
        kind = method.split("/")[1] if method.startswith("item/") else "elicitation"
        if kind == "fileChange" and self._lead():
            return self._decision(kind, p, "deny")
        auto = None
        if s["mode"] == "bypassPermissions":
            auto = "allow"
        elif kind == "fileChange" and s["mode"] == "acceptEdits":
            auto = "allow"
        elif self.data.get("job_id"):
            auto = "deny"
        if auto:
            return self._decision(kind, p, auto)

        main = thread == self.data.get("thread")
        who = ""
        reg = self._reg()
        if not main:
            node = reg.get(self.sid, thread) if reg is not None and thread else None
            who = f"Субагент {node.get('name') if node else thread}: "
        if kind == "commandExecution":
            tool = "Shell"
            inp = {"command": _shell_command(p.get("command") or (self.raw.get(p.get("itemId")) or {}).get("command")),
                   "cwd": p.get("cwd")}
            title = f"{who}Codex хочет выполнить команду"
            can_always = True
        elif kind == "fileChange":
            tool = "Изменение файлов"
            raw = convert_item(self.raw.get(p.get("itemId")) or {"type": "fileChange", "changes": []}) or {}
            inp = dict(raw.get("input") or {})
            if p.get("grantRoot"):
                inp["grant_root"] = p["grantRoot"]
            title = f"{who}Codex хочет изменить файлы"
            can_always = True
        elif kind == "permissions":
            tool = "Разрешения"
            inp = {"permissions": p.get("permissions"), "cwd": p.get("cwd")}
            title = f"{who}Codex просит дополнительные права"
            can_always = True
        else:
            tool = f"mcp__{p.get('serverName')}"
            inp = {k: p.get(k) for k in ("message", "url", "requestedSchema") if p.get(k) is not None}
            title = f"{who}MCP-сервер {p.get('serverName')} запрашивает подтверждение"
            can_always = False
        token = secrets.token_urlsafe(9)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        item = self._add({"kind": "permission", "id": f"perm:{token}", "token": token, "tool": tool, "input": inp,
                          "tool_use_id": f"cx:{self.turn_id}:{p.get('itemId')}" if main and p.get("itemId") else None,
                          "title": title, "reason": p.get("reason") or p.get("message"), "description": None,
                          "can_always": can_always, "state": "pending"})
        self.perms[token] = _Perm(fut, rid, thread, item)
        self.perm_by_rid[rid] = token
        if not main and reg is not None and thread and reg.get(self.sid, thread) is not None:
            reg.upsert(self.sid, thread, status="waiting", action="Ждёт разрешения")
        self.mgr.publish_all({"type": "attention", "sid": self.sid, "tool": tool})
        hooks = getattr(self.mgr, "hooks", None)
        if hooks:
            hooks.attention(self.sid, tool)
        from .runner import PERMISSION_TIMEOUT
        try:
            choice, _message, _updated = await asyncio.wait_for(asyncio.shield(fut), PERMISSION_TIMEOUT)
        except asyncio.TimeoutError:
            choice = "deny"
            self._finish_perm(token, "deny", "Нет ответа пользователя")
        if not main and reg is not None and thread and (reg.get(self.sid, thread) or {}).get("status") == "waiting":
            reg.upsert(self.sid, thread, status="running", action="Продолжает работу")
        return self._decision(kind, p, choice)

    @staticmethod
    def _decision(kind: str, p: dict, choice: str) -> dict:
        if kind in ("commandExecution", "fileChange"):
            return {"decision": {"allow": "accept", "always": "acceptForSession"}.get(choice, "decline")}
        if kind == "permissions":
            if choice not in ("allow", "always"):
                return {"permissions": {}, "scope": "turn"}
            asked = p.get("permissions") or {}
            granted = {k: v for k, v in asked.items() if v is not None and k in ("network", "fileSystem")}
            return {"permissions": granted, "scope": "session" if choice == "always" else "turn"}
        if choice in ("allow", "always"):
            return {"action": "accept", "content": {}, "_meta": None}
        return {"action": "decline", "content": None, "_meta": None}

    def _finish_perm(self, token: str, choice: str, message: str | None = None) -> bool:
        perm = self.perms.pop(token, None)
        if perm is None:
            return False
        self.perm_by_rid.pop(perm.rid, None)
        self._patch(perm.item["id"], state={"allow": "allowed", "always": "always"}.get(choice, "denied"))
        if not perm.future.done():
            perm.future.set_result((choice, message, None))
        return True

    def resolve(self, token: str, choice: str, message: str | None, updated_input: dict | None) -> bool:
        perm = self.perms.get(token)
        if perm is None or perm.future.done():
            return False
        return self._finish_perm(token, choice if choice in ("allow", "always") else "deny", message)

    def _deny_all(self, message: str) -> None:
        for token in list(self.perms):
            self._finish_perm(token, "deny", message)
