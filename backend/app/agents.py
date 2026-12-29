"""Реестр исполнителей сессии: субагенты, фоновые команды, отложенные пробуждения.

Узел описывает всё, что основной агент запустил для выполнения задачи. Узлы живут
по сессии воркера (sid движка, не общего чата) и сохраняются в data/agents/<sid>.json,
поэтому дерево переживает перезапуск сервера. Ленты субагентов (их тексты и вызовы
инструментов) держатся в памяти, пока сессия жива, а потом читаются с диска движка
(транскрипты субагентов Claude, rollout-файлы дочерних тредов Codex).

Узел:
  id           ключ: tool_use_id вызова Agent (Claude), id дочернего треда (Codex), id задачи,
               id скрытой сессии исполнителя (team)
  sid          сессия воркера, которой принадлежит узел
  engine       claude | codex | api
  source       delegation | team — запущен самим OMNEX (лента: живая или сохранённая в feed)
  kind         agent | shell | cron
  parent       id родительского узла или None (запустил основной агент)
  tool_use_id  id карточки вызова в ленте чата (без префикса общего чата)
  task_id      id задачи CLI (Claude: для stop_task)
  agent_id     id субагента на диске (Claude: agent-<id>.jsonl; Codex: id треда)
  name         тип/роль/имя: Explore, general-purpose, «James»
  role         роль (Codex agent_role)
  description  короткое описание задачи
  prompt       полный текст поручения
  model        модель субагента
  status       pending | running | waiting | completed | failed | stopped | scheduled
  background   работает в фоне (переживает ход)
  started, ended   время (unix, секунды)
  usage        {total_tokens, tool_uses, duration_ms}
  action, zone, detail   что делает прямо сейчас (для офиса и карточки)
  summary      итог работы
  can_stop     можно ли остановить из интерфейса
  due          для пробуждений: когда сработает
  depth        глубина вложенности (1 — запущен основным агентом)
"""

from __future__ import annotations

import builtins
import asyncio
import copy
import json
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ACTIVE = ("pending", "running", "waiting")
OWN_SOURCES = ("delegation", "team")  # исполнителей запускает сам OMNEX, а не CLI сессии
TERMINAL = ("completed", "failed", "stopped")
MAX_ITEMS = 600          # элементов в живой ленте одного субагента
MAX_NODES = 200          # узлов на сессию: старые завершённые выбрасываются
MAX_TEXT = 20_000
_ID = re.compile(r"^[\w.:-]{1,200}$")

PUBLIC = ("id", "sid", "engine", "kind", "parent", "tool_use_id", "task_id", "agent_id", "name", "role",
          "description", "prompt", "model", "status", "background", "started", "ended", "usage", "action",
          "zone", "detail", "summary", "can_stop", "due", "depth", "items", "source", "account_name", "patch_path")


def clip(text: Any, limit: int = MAX_TEXT) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit] + f"\n… обрезано, всего {len(text)} символов"


class Registry:
    """Узлы и живые ленты исполнителей всех сессий."""

    def __init__(self, mgr: Any, root: Path):
        self.mgr = mgr
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.nodes: dict[str, dict[str, dict]] = {}     # sid → id → узел
        self.items: dict[tuple[str, str], list[dict]] = {}  # (sid, id) → живая лента
        self.index: dict[tuple[str, str], dict[str, dict]] = {}
        self.loaders: dict[str, Any] = {}               # engine → объект с nodes_from_disk / items_from_disk
        self._lock = threading.Lock()
        self._dirty: set[str] = set()
        self._pending: dict[str, set[str]] = {}        # sid → id узлов, ждущих рассылки
        self._save_task: asyncio.TimerHandle | None = None

    # --- хранение ---
    def _path(self, sid: str) -> Path:
        return self.root / f"{sid}.json"

    def _read_nodes(self, sid: str) -> list[dict]:
        try:
            data = json.loads(self._path(sid).read_text("utf-8"))
        except (OSError, ValueError):
            return []
        return [node for node in data if isinstance(node, dict) and node.get("id")] if isinstance(data, list) else []

    def _load(self, sid: str) -> dict[str, dict]:
        nodes = self.nodes.get(sid)
        if nodes is not None:
            return nodes
        nodes = {node["id"]: node for node in self._read_nodes(sid)}
        # Сервер перезапускался: всё, что «работало», уже не работает.
        live = sid in getattr(self.mgr, "workers", {})
        changed = False
        for node in nodes.values():
            if not live and node.get("status") in ACTIVE:
                changed = True
                node.update(status="stopped", ended=node.get("ended") or node.get("updated") or time.time(),
                            action="Прерван перезапуском", can_stop=False)
        self.nodes[sid] = nodes
        if changed:
            self._schedule_save(sid)
        return nodes

    async def subagent_sessions(self, sids: set[str], threads: dict[str, str]) -> set[str]:
        """Find sidebar branches without opening transcripts or loading nodes into the registry."""
        if not sids:
            return set()
        live = {sid for sid in sids if any(n.get("kind") == "agent" for n in self.nodes.get(sid, {}).values())}
        unloaded = sids.difference(self.nodes)

        def find() -> set[str]:
            parents = live | {sid for sid in unloaded if any(n.get("kind") == "agent" for n in self._read_nodes(sid))}
            codex = {sid: threads[sid] for sid in sids - parents if sid in threads}
            claude = sids - parents - threads.keys()
            if claude and "claude" in self.loaders:
                parents.update(self.loaders["claude"].parent_sessions(claude))
            if codex and "codex" in self.loaders:
                parents.update(self.loaders["codex"].parent_sessions(codex))
            return parents

        return await asyncio.to_thread(find)

    def _schedule_save(self, sid: str) -> None:
        self._dirty.add(sid)
        if self._save_task is not None:
            return
        try:
            self._save_task = asyncio.get_running_loop().call_later(1.0, self._flush_saves)
        except RuntimeError:
            self._flush_saves()

    def _flush_saves(self) -> None:
        self._save_task = None
        dirty, self._dirty = self._dirty, set()
        for sid in dirty:
            nodes = self.nodes.get(sid)
            if nodes is None:
                continue
            try:
                path = self._path(sid)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(list(nodes.values()), ensure_ascii=False), "utf-8")
                tmp.replace(path)
            except OSError:
                log.exception("Не удалось сохранить исполнителей %s", sid)

    def flush(self) -> None:
        if self._save_task is not None:
            self._save_task.cancel()
            self._save_task = None
        self._flush_saves()

    # --- узлы ---
    def get(self, sid: str, node_id: str) -> dict | None:
        return self._load(sid).get(node_id)

    def find(self, sid: str, **match: Any) -> dict | None:
        for node in self._load(sid).values():
            if all(node.get(k) == v for k, v in match.items()):
                return node
        return None

    def upsert(self, sid: str, node_id: str, **fields: Any) -> dict:
        nodes = self._load(sid)
        node = nodes.get(node_id)
        now = time.time()
        if node is None:
            node = nodes[node_id] = {"id": node_id, "sid": sid, "engine": "claude", "kind": "agent", "parent": None,
                                     "tool_use_id": None, "task_id": None, "agent_id": None, "name": "субагент",
                                     "role": None, "description": "", "prompt": None, "model": None,
                                     "status": "running", "background": False, "started": now, "ended": None,
                                     "usage": None, "action": "Получает задачу", "zone": "meeting", "detail": "",
                                     "summary": None, "can_stop": False, "due": None, "depth": 1, "items": 0}
            self._trim(nodes)
        status = fields.get("status")
        if status in TERMINAL and node.get("status") not in TERMINAL:
            fields.setdefault("ended", now)
            fields.setdefault("can_stop", False)
            fields.setdefault("zone", "lounge")
            fields.setdefault("action", {"completed": "Закончил", "failed": "Закончил с ошибкой",
                                         "stopped": "Остановлен"}[status])
            fields.setdefault("detail", "")
        elif status in TERMINAL and node.get("status") in TERMINAL:
            # Повторное «завершение» (уведомление после результата): не затираем время и итог.
            fields.pop("ended", None)
            if not fields.get("summary"):
                fields.pop("summary", None)
        if "prompt" in fields:
            fields["prompt"] = clip(fields["prompt"], 8000) if fields["prompt"] else fields["prompt"]
        if "summary" in fields and fields["summary"]:
            fields["summary"] = clip(fields["summary"], 8000)
        changed = False
        for key, value in fields.items():
            if node.get(key) != value:
                node[key] = value
                changed = True
        if changed:
            node["updated"] = now
            self._changed(sid, node_id)
        return node

    def _trim(self, nodes: dict[str, dict]) -> None:
        if len(nodes) <= MAX_NODES:
            return
        done = sorted((n for n in nodes.values() if n.get("status") not in ACTIVE),
                      key=lambda n: n.get("updated") or n.get("started") or 0)
        for node in done[: len(nodes) - MAX_NODES]:
            nodes.pop(node["id"], None)
            self.items.pop((node["sid"], node["id"]), None)
            self.index.pop((node["sid"], node["id"]), None)

    def remove(self, sid: str, node_id: str) -> None:
        nodes = self._load(sid)
        if nodes.pop(node_id, None) is not None:
            self.items.pop((sid, node_id), None)
            self.index.pop((sid, node_id), None)
            self._schedule_save(sid)
            self._send(sid, {"type": "agents", "removed": [node_id]})

    def disk_nodes(self, sid: str) -> list[dict]:
        """Узлы с диска движка. Только чтение — можно звать из потока."""
        loader = self.loaders.get(self._engine(sid))
        if loader is None or not hasattr(loader, "nodes_from_disk"):
            return []
        try:
            return loader.nodes_from_disk(sid) or []
        except Exception:
            log.exception("Исполнители %s: не удалось прочитать диск", sid)
            return []

    def list(self, sid: str, disk_nodes: list[dict] | None = None) -> list[dict]:
        """Узлы сессии вместе с найденными на диске. Меняет реестр — только из цикла asyncio."""
        nodes = self._load(sid)
        if disk_nodes is None:
            disk_nodes = self.disk_nodes(sid)
        if disk_nodes:
            try:
                for disk in disk_nodes:
                    known = nodes.get(disk["id"])
                    if known is None:
                        nodes[disk["id"]] = {**disk, "sid": sid}
                    else:
                        # Диск знает то, чего могло не быть в живом потоке: id субагента, имя, роль.
                        for key in ("agent_id", "name", "role", "model", "description", "prompt"):
                            if disk.get(key) and (not known.get(key) or known.get(key) == "субагент"):
                                known[key] = disk[key]
                        if disk.get("status") in TERMINAL and known.get("status") in ACTIVE and sid not in self.mgr.workers:
                            known.update(status=disk["status"], ended=disk.get("ended") or known.get("ended"))
            except Exception:
                log.exception("Исполнители %s: не удалось прочитать диск", sid)
        return [self.public(n) for n in nodes.values()]

    @staticmethod
    def public(node: dict) -> dict:
        return {k: node.get(k) for k in PUBLIC}

    def _engine(self, sid: str) -> str:
        try:
            return self.mgr.engine_of(sid)
        except Exception:
            return "claude"

    def active(self, sid: str) -> list[dict]:
        return [n for n in self._load(sid).values() if n.get("status") in ACTIVE]

    def finish_all(self, sid: str, status: str = "stopped", *, background: bool = False) -> None:
        """Ход закончился: синхронные субагенты не могут работать дальше. Фоновые — только если background."""
        for node in list(self._load(sid).values()):
            if (node.get("source") not in OWN_SOURCES and node.get("status") in ACTIVE
                    and (background or not node.get("background"))):
                self.upsert(sid, node["id"], status=status)

    # --- ленты субагентов ---
    def add_item(self, sid: str, node_id: str, item: dict) -> None:
        key = (sid, node_id)
        items = self.items.setdefault(key, [])
        index = self.index.setdefault(key, {})
        if item.get("id") in index:
            self.patch_item(sid, node_id, item["id"], **{k: v for k, v in item.items() if k != "id"})
            return
        items.append(item)
        index[item["id"]] = item
        if len(items) > MAX_ITEMS:
            for old in items[: len(items) - MAX_ITEMS]:
                index.pop(old.get("id"), None)
            del items[: len(items) - MAX_ITEMS]
        node = self._load(sid).get(node_id)
        if node is not None:
            node["items"] = (node.get("items") or 0) + 1
        self._send(sid, {"type": "agent_item", "agent": node_id, "child": sid, "op": "add", "item": copy.deepcopy(item)})

    def patch_item(self, sid: str, node_id: str, item_id: str, **fields: Any) -> None:
        item = self.index.get((sid, node_id), {}).get(item_id)
        if item is None:
            return
        item.update(fields)
        self._send(sid, {"type": "agent_item", "agent": node_id, "child": sid, "op": "patch", "id": item_id,
                         "set": copy.deepcopy(fields)})

    def find_item(self, sid: str, item_id: str) -> tuple[str, dict] | None:
        """Ищет элемент по id во всех живых лентах сессии (результат инструмента субагента)."""
        for (s, node_id), index in self.index.items():
            if s == sid and item_id in index:
                return node_id, index[item_id]
        return None

    def items_of(self, sid: str, node_id: str) -> list[dict]:
        node = self._load(sid).get(node_id)
        if node is None:
            raise KeyError(node_id)
        live = self.items.get((sid, node_id))
        if node.get("source") in OWN_SOURCES:
            return copy.deepcopy(live or node.get("feed") or [])
        loader = self.loaders.get(node.get("engine") or self._engine(sid))
        disk: list[dict] = []
        if loader is not None and hasattr(loader, "items_from_disk"):
            try:
                disk = loader.items_from_disk(sid, node) or []
            except Exception:
                log.exception("Лента исполнителя %s/%s: не удалось прочитать диск", sid, node_id)
        if not live:
            return disk
        if len(disk) > len(live):
            return disk  # на диске полнее (живой поток начался после перезапуска)
        return copy.deepcopy(live)

    # --- рассылка ---
    def _changed(self, sid: str, node_id: str) -> None:
        self._schedule_save(sid)
        pending = self._pending.setdefault(sid, set())
        first = not pending
        pending.add(node_id)
        if first:
            try:
                asyncio.get_running_loop().call_later(0.15, self._flush_nodes, sid)
            except RuntimeError:
                self._flush_nodes(sid)

    def _flush_nodes(self, sid: str) -> None:
        ids = self._pending.pop(sid, set())
        nodes = self._load(sid)
        out = [self.public(nodes[i]) for i in ids if i in nodes]
        if out:
            self._send(sid, {"type": "agents", "nodes": out})
            activity = getattr(self.mgr, "activity", None)
            team = getattr(self.mgr, "team", None)
            # фоновые задачи самого исполнителя не должны вывести его скрытую сессию в «офис»
            if activity is not None and not (team and team.is_worker(sid)):
                activity.agents_changed(sid)

    def _send(self, sid: str, msg: dict) -> None:
        """Сообщение уходит подписчикам общего чата (если сессия — его агент) или самой сессии."""
        convs = getattr(self.mgr, "conversations", None)
        chat = convs.owners.get(sid) if convs is not None else None
        target = chat.sid if chat else sid
        msg = {**msg, "sid": target, "child": sid}
        try:
            self.mgr._publish(target, msg)
        except Exception:
            log.exception("Исполнители: рассылка")

    def session_children(self, sid: str) -> builtins.list[str]:
        convs = getattr(self.mgr, "conversations", None)
        chat = convs.get(sid) if convs is not None else None
        return [a["sid"] for a in chat.data["agents"].values()] if chat else [sid]

    def snapshot_for(self, sid: str, disk: dict[str, list[dict]] | None = None) -> dict:
        """Все узлы для подписчика: у общего чата — узлы всех его агентов."""
        nodes: list[dict] = []
        for child in self.session_children(sid):
            nodes += self.list(child, (disk or {}).get(child))
        return {"type": "agents", "sid": sid, "nodes": nodes, "replace": True}

    async def snapshot(self, sid: str) -> dict:
        """Диск читается в потоке, реестр меняется в цикле — без гонок с живыми событиями."""
        children = self.session_children(sid)
        disk = await asyncio.to_thread(lambda: {c: self.disk_nodes(c) for c in children})
        return self.snapshot_for(sid, disk)

    def resolve_child(self, sid: str, node_id: str) -> str | None:
        """Сессия воркера, которой принадлежит узел, по id общего чата или самой сессии."""
        for child in self.session_children(sid):
            if node_id in self._load(child):
                return child
        return None

    async def stop(self, sid: str, node_id: str) -> None:
        node = self._load(sid).get(node_id)
        if node is None:
            raise KeyError(node_id)
        if node.get("status") not in ACTIVE + ("scheduled",):
            raise ValueError("Исполнитель уже завершён")
        if node.get("source") == "delegation":
            await self.mgr.delegation.stop(sid, node)
            return
        if node.get("source") == "team":
            await self.mgr.team.stop(sid, node)
            return
        worker = self.mgr.workers.get(sid)
        stop = getattr(worker, "stop_agent", None) if worker is not None else None
        if stop is None:
            raise ValueError("Остановить отдельно нельзя: сессия не запущена или движок этого не умеет")
        await stop(node)


def valid_id(value: str) -> bool:
    return bool(_ID.match(value or ""))
