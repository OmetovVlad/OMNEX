"""Субагенты Codex по rollout-файлам тредов.

`codex exec --json` не сообщает о запуске субагента (spawn_agent в мультиагентности v2 —
обычный function_call), зато всё пишется в rollout-файлы ~/.codex/sessions:

  родительский тред  event_msg/item_completed {thread_id, item: SubAgentActivity
                     {id (= call_id spawn_agent), kind: started|interacted|interrupted|completed,
                      agent_thread_id, agent_path "/root/probe", model, reasoning_effort}}
                     response_item/agent_message {author "/root/probe", recipient "/root",
                      content: "Message Type: FINAL_ANSWER ... Payload:\\n<итог>"}
  дочерний тред      session_meta {id, source.subagent.thread_spawn {parent_thread_id, depth,
                      agent_path, agent_nickname, agent_role}}; затем копия префикса родителя,
                     затем свои события event_msg с thread_id == id дочернего треда.

Tracker читает файлы инкрементально (по смещению) во время хода и раскладывает это в реестр
исполнителей (agents.Registry) и в карточки ленты основного чата. Loader восстанавливает
дерево и ленты субагентов старых чатов.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

from .accounts import SYSTEM_DIR
from .agents import clip

log = logging.getLogger(__name__)

CODEX_HOME = SYSTEM_DIR["codex"]
FINAL_MARK = "Payload:\n"


# --- поиск rollout-файлов ---
_paths: dict[str, Path] = {}
_misses: dict[str, float] = {}
_paths_lock = threading.Lock()


def find_rollout(thread: str, near: Path | None = None) -> Path | None:
    """Файл треда. Сначала ищем рядом с родителем (та же дата), потом везде, но не чаще раза в 10 с."""
    try:
        uuid.UUID(thread)
    except (ValueError, TypeError):
        return None
    with _paths_lock:
        hit = _paths.get(thread)
    if hit is not None and hit.is_file():
        return hit
    pattern = f"rollout-*{thread}.jsonl"
    found = None
    if near is not None and near.parent.is_dir():
        found = next(near.parent.glob(pattern), None)
    if found is None:
        now = time.monotonic()
        if now - _misses.get(thread, -1e9) < 10:
            return None
        for directory in ("sessions", "archived_sessions"):
            found = next((CODEX_HOME / directory).rglob(pattern), None)
            if found is not None:
                break
        if found is None:
            _misses[thread] = now
            return None
    with _paths_lock:
        _paths[thread] = found
    return found


def _ts(event: dict) -> float | None:
    raw = event.get("timestamp")
    if not isinstance(raw, str):
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _final_text(content: Any) -> str:
    parts = [c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") in ("input_text", "output_text", "text")]
    text = "".join(parts)
    return text.split(FINAL_MARK, 1)[1].strip() if FINAL_MARK in text else ""


def _message_kind(content: Any) -> str:
    for c in content or []:
        if isinstance(c, dict) and isinstance(c.get("text"), str) and c["text"].startswith("Message Type:"):
            return c["text"].split("\n", 1)[0].removeprefix("Message Type:").strip()
    return ""


def _command(cmd: Any) -> str:
    if isinstance(cmd, list):
        if len(cmd) >= 3 and str(cmd[0]).lower().endswith(("powershell.exe", "pwsh.exe", "bash", "bash.exe", "sh", "cmd.exe")) \
                and cmd[1] in ("-Command", "-c", "-lc", "/c"):
            return str(cmd[2])
        return " ".join(str(x) for x in cmd)
    return str(cmd or "")


def convert_item(it: dict) -> dict | None:
    """ThreadItem из rollout (TitleCase, snake_case-поля) → элемент ленты."""
    t, iid = it.get("type"), it.get("id")
    if not iid:
        return None
    if t == "AgentMessage":
        text = "".join(c.get("text", "") for c in it.get("content") or [] if isinstance(c, dict))
        return {"kind": "text", "id": iid, "text": text} if text.strip() else None
    if t == "Reasoning":
        text = "\n\n".join(x for x in it.get("summary_text") or [] if isinstance(x, str))
        return {"kind": "thinking", "id": iid, "text": text} if text.strip() else None
    if t == "CommandExecution":
        done = it.get("status") not in (None, "in_progress", "inProgress")
        res = {"text": clip(it.get("aggregated_output") or "", 30_000),
               "is_error": it.get("status") == "failed" or (it.get("exit_code") or 0) != 0} if done else None
        return {"kind": "tool", "id": iid, "name": "Shell", "input": {"command": _command(it.get("command"))}, "result": res}
    if t == "McpToolCall":
        res = None
        if it.get("status") not in (None, "in_progress", "inProgress"):
            r = it.get("result") or {}
            text = "\n".join(c.get("text", "") for c in (r.get("content") or []) if isinstance(c, dict)) if isinstance(r, dict) else str(r)
            res = {"text": clip(text, 30_000), "is_error": it.get("status") == "failed" or bool(isinstance(r, dict) and r.get("isError"))}
        return {"kind": "tool", "id": iid, "name": f"mcp__{it.get('server')}__{it.get('tool')}",
                "input": it.get("arguments") if isinstance(it.get("arguments"), dict) else {}, "result": res}
    if t == "FileChange":
        changes = it.get("changes") or []
        if isinstance(changes, dict):
            changes = [{"path": p, **(v if isinstance(v, dict) else {})} for p, v in changes.items()]
        text = "\n".join(f"{c.get('kind', '')} {c.get('path', '')}" for c in changes if isinstance(c, dict))
        return {"kind": "tool", "id": iid, "name": "Изменение файлов",
                "input": {"file_path": changes[0].get("path") if len(changes) == 1 else f"{len(changes)} файлов",
                          "changes": changes},
                "result": {"text": text, "is_error": it.get("status") == "failed"}}
    if t == "Extension" and it.get("kind") == "web.search":
        return {"kind": "tool", "id": iid, "name": "WebSearch", "input": {"query": it.get("query") or ""},
                "result": {"text": "", "is_error": False}}
    if t == "SubAgentActivity" and it.get("kind") == "started":
        path = it.get("agent_path") or ""
        return {"kind": "tool", "id": iid, "name": "Agent",
                "input": {"subagent_type": path.rsplit("/", 1)[-1] or "субагент", "description": path,
                          "engine": "codex", "thread": it.get("agent_thread_id")}, "result": None}
    return None


class _File:
    """Инкрементальное чтение rollout: только целые строки, смещение запоминается."""

    def __init__(self, path: Path):
        self.path = path
        self.offset = 0

    def read(self) -> list[dict]:
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if size < self.offset:
            self.offset = 0
        if size == self.offset:
            return []
        out = []
        with self.path.open("rb") as f:
            f.seek(self.offset)
            data = f.read(size - self.offset)
        end = data.rfind(b"\n")
        if end < 0:
            return []
        self.offset += end + 1
        for raw in data[: end + 1].split(b"\n"):
            if not raw.strip():
                continue
            try:
                out.append(json.loads(raw))
            except (ValueError, UnicodeDecodeError):
                continue
        return out


class _Thread:
    """Состояние одного треда (основного или дочернего) при разборе."""

    def __init__(self, tid: str, path: Path, parent: str | None, own_path: str | None):
        self.tid, self.file, self.parent = tid, _File(path), parent
        self.agent_path = own_path   # "/root" у основного, "/root/probe" у дочернего
        self.own = parent is None    # события дочернего файла до его собственных — копия префикса родителя
        self.tokens: int | None = None
        self.tools = 0


class Scanner:
    """Разбор дерева тредов. Не трогает asyncio: возвращает список действий для применения в цикле."""

    def __init__(self, main_thread: str):
        self.main = main_thread
        self.threads: dict[str, _Thread] = {}
        self.paths: dict[str, str] = {}   # agent_path → thread id
        self.pending: dict[str, dict] = {}  # дочерний тред без найденного файла: thread → параметры

    def scan(self) -> list[tuple]:
        actions: list[tuple] = []
        if self.main not in self.threads:
            path = find_rollout(self.main)
            if path is None:
                return actions
            self.threads[self.main] = _Thread(self.main, path, None, "/root")
        for tid in list(self.pending):
            self._attach(tid, self.pending[tid], actions)
        for th in list(self.threads.values()):
            self._read(th, actions)
        return actions

    def _attach(self, tid: str, info: dict, actions: list) -> None:
        parent = self.threads.get(info["parent"])
        path = find_rollout(tid, parent.file.path if parent else None)
        if path is None:
            self.pending[tid] = info
            return
        self.pending.pop(tid, None)
        th = self.threads[tid] = _Thread(tid, path, info["parent"], info.get("path"))
        self._read(th, actions)

    def _read(self, th: _Thread, actions: list) -> None:
        for event in th.file.read():
            etype = event.get("type")
            p = event.get("payload") or {}
            ptype = p.get("type")
            if etype == "session_meta" and th.parent is not None and p.get("id") == th.tid:
                spawn = ((p.get("source") or {}).get("subagent") or {}).get("thread_spawn") or {} \
                    if isinstance(p.get("source"), dict) else {}
                nickname = p.get("agent_nickname") or spawn.get("agent_nickname")
                role = p.get("agent_role") or spawn.get("agent_role")
                th.agent_path = p.get("agent_path") or spawn.get("agent_path") or th.agent_path
                if th.agent_path:
                    self.paths[th.agent_path] = th.tid
                actions.append(("node", th.tid, {k: v for k, v in {
                    "name": nickname, "role": role, "depth": spawn.get("depth"),
                    "description": th.agent_path, "agent_id": th.tid}.items() if v}))
                continue
            if etype == "event_msg" and p.get("thread_id") == th.tid:
                th.own = True
            if not th.own:
                continue
            if etype == "event_msg" and ptype == "item_completed" and p.get("thread_id") == th.tid:
                item = p.get("item") or {}
                if item.get("type") == "SubAgentActivity":
                    self._activity(th, item, event, actions)
                if th.parent is not None:
                    conv = convert_item(item)
                    if conv is not None:
                        if conv["kind"] == "tool":
                            th.tools += 1
                        actions.append(("item", th.tid, conv))
                        last = conv.get("name") if conv["kind"] == "tool" else conv["kind"]
                        actions.append(("node", th.tid, {"action": _action(last), "detail": _detail(conv),
                                                         "usage": {"total_tokens": th.tokens, "tool_uses": th.tools,
                                                                   "duration_ms": None}}))
            elif etype == "event_msg" and ptype == "token_count" and th.parent is not None:
                total = ((p.get("info") or {}).get("total_token_usage") or {}).get("total_tokens")
                if isinstance(total, int):
                    th.tokens = total
            elif etype == "response_item" and ptype == "agent_message":
                author, recipient = p.get("author"), p.get("recipient")
                kind = _message_kind(p.get("content"))
                if recipient == th.agent_path and author in self.paths and kind == "FINAL_ANSWER":
                    actions.append(("node", self.paths[author], {"summary": _final_text(p.get("content")) or None}))
                elif th.parent is not None and recipient == th.agent_path and kind == "NEW_TASK":
                    text = _final_text(p.get("content"))
                    if text:
                        actions.append(("node", th.tid, {"prompt": text}))
                        actions.append(("item", th.tid, {"kind": "user", "id": p.get("id") or f"task:{th.tid}",
                                                         "text": text, "images": 0}))

    def _activity(self, th: _Thread, item: dict, event: dict, actions: list) -> None:
        child, kind = item.get("agent_thread_id"), item.get("kind")
        if not child or child == th.tid:
            return
        path = item.get("agent_path") or ""
        if path:
            self.paths[path] = child
        if kind == "started":
            fields = {"engine": "codex", "kind": "agent", "parent": None if th.parent is None else th.tid,
                      "name": path.rsplit("/", 1)[-1] or "субагент", "description": path, "agent_id": child,
                      "model": item.get("model"), "status": "running", "action": "Получает задачу",
                      "zone": "meeting", "started": _ts(event) or time.time(), "tool_use_id": item.get("id"),
                      "background": True}
            actions.append(("spawn", child, fields, th.parent is None))
            if child not in self.threads:
                self._attach(child, {"parent": th.tid, "path": path}, actions)
        elif kind == "completed":
            actions.append(("node", child, {"status": "completed"}))
        elif kind == "interrupted":
            actions.append(("node", child, {"status": "stopped"}))
        elif kind == "interacted":
            actions.append(("node", child, {"status": "running", "action": "Получил сообщение"}))


def _action(name: str | None) -> str:
    from .activity import zone_of
    if name in ("text",):
        return "Пишет ответ"
    if name in ("thinking", None):
        return "Размышляет"
    return zone_of(name)[1]


def _detail(item: dict) -> str:
    if item.get("kind") != "tool":
        return ""
    from .activity import detail_of
    return detail_of(item.get("name") or "", item.get("input") or {})


def _zone(name: str | None) -> str:
    from .activity import zone_of
    return zone_of(name)[0] if name and name not in ("text", "thinking") else "desk"


class Tracker:
    """Живое отслеживание субагентов хода Codex (для exec и app-server воркеров)."""

    def __init__(self, worker: Any):
        self.worker = worker
        self.scanner: Scanner | None = None
        self.cards: dict[str, str] = {}   # тред субагента → id карточки в ленте основного чата
        self._lock = threading.Lock()
        try:
            self.loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            self.loop = None
        self._loop_thread = threading.get_ident() if self.loop else None
        # Карточки субагентов из прошлых ходов (лента Codex сохраняется на диск)
        for item in getattr(worker, "items", []) or []:
            thread = (item.get("input") or {}).get("thread") if item.get("kind") == "tool" else None
            if thread:
                self.cards[thread] = item["id"]

    def poll(self) -> None:
        """Читает новые строки rollout (можно из потока); изменения применяются в цикле asyncio."""
        thread = (self.worker.data or {}).get("thread")
        if not thread:
            return
        with self._lock:
            if self.scanner is None or self.scanner.main != thread:
                self.scanner = Scanner(thread)
            try:
                actions = self.scanner.scan()
            except Exception:
                log.exception("Codex %s: разбор субагентов", self.worker.sid)
                return
        if not actions:
            return
        if self.loop is None or threading.get_ident() == self._loop_thread:
            self._apply(actions)
        else:
            self.loop.call_soon_threadsafe(self._apply, actions)

    async def apoll(self) -> None:
        await asyncio.to_thread(self.poll)

    def _apply(self, actions: list[tuple]) -> None:
        reg = getattr(self.worker.mgr, "agents", None)
        if reg is None:
            return
        sid = self.worker.sid
        started_turn = getattr(self.worker, "started_turn", 0) or 0
        for action in actions:
            try:
                kind = action[0]
                if kind == "spawn":
                    _, child, fields, top = action
                    old = reg.get(sid, child)
                    fresh = old is None and (fields.get("started") or 0) >= started_turn - 5
                    if old is not None and old.get("status") in ("completed", "stopped", "failed"):
                        fields = {k: v for k, v in fields.items() if k not in ("status", "action", "zone", "started")}
                    reg.upsert(sid, child, **fields)
                    if top and fresh and child not in self.cards:
                        card = f"cx:{getattr(self.worker, 'turn_id', 'x')}:{fields.get('tool_use_id') or child}"
                        self.cards[child] = card
                        reg.upsert(sid, child, tool_use_id=card)
                        if card not in self.worker.index:
                            self.worker._add({"kind": "tool", "id": card, "name": "Agent", "result": None,
                                              "input": {"subagent_type": fields.get("name"), "description": fields.get("description"),
                                                        "engine": "codex", "thread": child}})
                    elif child in self.cards:
                        reg.upsert(sid, child, tool_use_id=self.cards[child])
                elif kind == "node":
                    _, child, fields = action
                    current = reg.get(sid, child)
                    if current is None:
                        continue
                    if current.get("status") in ("completed", "stopped", "failed") and "status" not in fields:
                        # после завершения «что делает сейчас» уже не обновляем
                        fields = {k: v for k, v in fields.items() if k not in ("action", "detail", "zone")}
                    node = reg.upsert(sid, child, **fields)
                    if "action" in fields and node.get("status") in ("running", "pending"):
                        reg.upsert(sid, child, zone=_zone_for(fields["action"]))
                    card = self.cards.get(child)
                    if card and card in self.worker.index:
                        inp = dict(self.worker.index[card].get("input") or {})
                        if fields.get("name") and inp.get("subagent_type") != fields["name"]:
                            inp["subagent_type"] = fields["name"]
                            self.worker._patch(card, input=inp)
                        if node.get("status") in ("completed", "stopped", "failed") and \
                                (self.worker.index[card].get("result") is None or fields.get("summary")):
                            self.worker._patch(card, result={"text": node.get("summary") or
                                                             ("Остановлен" if node["status"] == "stopped" else "Готово"),
                                                             "is_error": node["status"] == "failed"})
                elif kind == "item":
                    _, child, item = action
                    if reg.get(sid, child) is not None:
                        reg.add_item(sid, child, item)
            except Exception:
                log.exception("Codex %s: применение события субагента", sid)

    def finish(self, stopped: bool, process_ended: bool = True) -> None:
        """Ход закончился. В exec процесс Codex завершается — вместе с ним и его субагенты."""
        self.poll()
        if not process_ended:
            return
        reg = getattr(self.worker.mgr, "agents", None)
        if reg is None:
            return

        def close() -> None:
            for node in reg.active(self.worker.sid):
                if node.get("engine") == "codex" and node.get("source") not in ("delegation", "team"):
                    reg.upsert(self.worker.sid, node["id"], status="stopped" if stopped else "completed")
                    card = self.cards.get(node["id"])
                    if card and card in self.worker.index and self.worker.index[card].get("result") is None:
                        self.worker._patch(card, result={"text": node.get("summary") or "Завершён вместе с ходом",
                                                         "is_error": False})
        if self.loop is None or threading.get_ident() == self._loop_thread:
            close()
        else:
            self.loop.call_soon_threadsafe(close)


def _zone_for(action: str) -> str:
    return {"Выполняет команду": "terminal", "Правит файлы": "desk", "Изучает код": "library",
            "Ищет в интернете": "web", "Читает страницу": "web", "Работает в браузере": "web",
            "Пишет ответ": "desk", "Размышляет": "desk"}.get(action, "workshop")


class Loader:
    """Дерево и ленты субагентов Codex из rollout-файлов (для чатов без живого воркера)."""

    def __init__(self, store: Any):
        self.store = store  # codex.Store: data["thread"] по sid
        self._cache: dict[str, tuple[float, list[dict]]] = {}

    @staticmethod
    @lru_cache(maxsize=4096)
    def _spawn_parent(path: Path) -> str | None:
        with path.open(encoding="utf-8") as f:
            event = json.loads(f.readline())
        if not isinstance(event, dict) or event.get("type") != "session_meta":
            return None
        meta = event.get("payload")
        source = meta.get("source") if isinstance(meta, dict) else None
        subagent = source.get("subagent") if isinstance(source, dict) else None
        spawn = subagent.get("thread_spawn") if isinstance(subagent, dict) else None
        parent = spawn.get("parent_thread_id") if isinstance(spawn, dict) else None
        return parent if isinstance(parent, str) else None

    def parent_sessions(self, threads: dict[str, str]) -> set[str]:
        parents = set()
        for directory in ("sessions", "archived_sessions"):
            for path in (CODEX_HOME / directory).rglob("rollout-*.jsonl"):
                try:
                    if parent := self._spawn_parent(path):
                        parents.add(parent)
                except (OSError, ValueError):
                    continue
        return {sid for sid, thread in threads.items() if thread in parents}

    def nodes_from_disk(self, sid: str) -> list[dict]:
        data = self.store.get(sid) if self.store.exists(sid) else None
        thread = (data or {}).get("thread")
        if not thread:
            return []
        path = find_rollout(thread)
        if path is None:
            return []
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return []
        cached = self._cache.get(sid)
        if cached and cached[0] == mtime:
            return cached[1]
        scanner = Scanner(thread)
        nodes: dict[str, dict] = {}
        for action in scanner.scan():
            if action[0] == "spawn":
                _, child, fields, _top = action
                nodes.setdefault(child, {"id": child, "status": "completed", "can_stop": False, "items": 0})
                nodes[child].update(fields)
                nodes[child]["status"] = "running"
            elif action[0] == "node" and action[1] in nodes:
                nodes[action[1]].update({k: v for k, v in action[2].items() if k not in ("action", "detail")})
            elif action[0] == "item" and action[1] in nodes:
                nodes[action[1]]["items"] = (nodes[action[1]].get("items") or 0) + 1
        out = []
        for node in nodes.values():
            # Живого процесса нет: «работает» на диске — значит, прерван вместе с ходом.
            if node.get("status") == "running":
                node["status"] = "stopped"
            node.update(engine="codex", kind="agent", zone="lounge",
                        action={"completed": "Закончил", "stopped": "Остановлен"}.get(node["status"], ""), detail="")
            # Карточка в ленте чата: id ставит Tracker при живом ходе; для старых чатов ищем по треду.
            for item in (data or {}).get("items") or []:
                if item.get("kind") == "tool" and (item.get("input") or {}).get("thread") == node["id"]:
                    node["tool_use_id"] = item["id"]
                    break
            else:
                node["tool_use_id"] = None
            out.append(node)
        self._cache[sid] = (mtime, out)
        return out

    def items_from_disk(self, sid: str, node: dict) -> list[dict]:
        data = self.store.get(sid) if self.store.exists(sid) else None
        thread = (data or {}).get("thread")
        if not thread:
            return []
        scanner = Scanner(thread)
        items: dict[str, dict] = {}
        order: list[str] = []
        for action in scanner.scan():
            if action[0] == "item" and action[1] == node["id"]:
                item = action[2]
                if item["id"] not in items:
                    order.append(item["id"])
                    items[item["id"]] = item
                else:
                    items[item["id"]].update(item)
        return [items[i] for i in order]
