"""Исполнители сессии Claude Code: субагенты (Agent/Task), фоновые команды, пробуждения.

Источники (claude-agent-sdk):
  * AssistantMessage/UserMessage с parent_tool_use_id — живая лента субагента (с
    forward_subagent_text=True приходят и тексты, и размышления);
  * TaskStartedMessage / TaskProgressMessage / TaskUpdatedMessage / TaskNotificationMessage —
    жизненный цикл задач: task_id (для client.stop_task), токены, последний инструмент, итог;
  * UserMessage.tool_use_result вызова Agent — agentId, статус (async_launched / completed),
    итоговые токены и время;
  * на диске: <projects>/<проект>/<sid>/subagents/agent-<agentId>.jsonl и .meta.json
    (toolUseId, agentType, description, requestShape) — для истории.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Any

import claude_agent_sdk as sdk

from .activity import detail_of, zone_of
from .agents import OWN_SOURCES, TERMINAL, clip
from .history import convert, result_text

log = logging.getLogger(__name__)

DELEGATE = ("Agent", "Task")
CRON = ("CronCreate", "ScheduleWakeup")
AGENT_TASKS = ("local_agent", "remote_agent", "local_workflow", "in_process_teammate")
LIVE = ("running", "pending", "waiting", "scheduled")  # ещё не закончилось
STATUS = {"completed": "completed", "failed": "failed", "killed": "stopped", "stopped": "stopped",
          "paused": "waiting", "pending": "pending", "running": "running"}
_AGENT_ID = re.compile(r"agentId:\s*([0-9a-z]{6,40})")
_REPORT = re.compile(r"The report follows:\s*", re.S)
_TAIL = re.compile(r"\s*(?:agentId:\s*[0-9a-z]+\s*\(.*?\)\s*)?(?:<usage>.*?</usage>\s*)?$", re.S)


def clean_report(text: str | None) -> str | None:
    """Итог субагента без служебной обёртки CLI: «[Subagent hand-back] … The report follows:», agentId, <usage>."""
    if not text:
        return text
    text = re.sub(r"<tools-used-before-summary>.*?</tools-used-before-summary>\s*", "", text, flags=re.S)
    parts = _REPORT.split(text, maxsplit=1)
    if len(parts) == 2:
        text = parts[1]
    text = _TAIL.sub("", text)
    return text.strip() or None


def _projects_dir() -> Path:
    from claude_agent_sdk._internal.sessions import _get_projects_dir
    return _get_projects_dir()


class ClaudeAgents:
    """Привязка к одному runner.Worker."""

    def __init__(self, worker: Any):
        self.worker = worker

    @property
    def reg(self):
        return getattr(self.worker.mgr, "agents", None)

    @property
    def sid(self) -> str:
        return self.worker.sid

    # --- вызовы основного агента ---
    def tool_use(self, block: Any, parent: str | None = None) -> None:
        reg = self.reg
        if reg is None or not isinstance(block.input, dict):
            return
        data = block.input
        if block.name in DELEGATE:
            depth = 1
            if parent:
                pnode = reg.get(self.sid, parent)
                depth = (pnode.get("depth") or 1) + 1 if pnode else 2
            reg.upsert(self.sid, block.id, engine="claude", kind="agent", parent=parent, tool_use_id=block.id,
                       name=data.get("subagent_type") or data.get("name") or "general-purpose",
                       description=data.get("description") or "", prompt=data.get("prompt"),
                       model=data.get("model"), background=bool(data.get("run_in_background")), depth=depth,
                       status=reg.get(self.sid, block.id).get("status") if reg.get(self.sid, block.id) else "running")
        elif block.name in ("Bash", "PowerShell") and data.get("run_in_background") and data.get("command"):
            # Узел фоновой команды появится по TaskStarted; заранее запоминаем саму команду как описание.
            node = reg.get(self.sid, block.id)
            reg.upsert(self.sid, block.id, engine="claude", kind="shell", parent=parent, tool_use_id=block.id,
                       name="Фоновая команда", description=str(data.get("description") or data["command"])[:300],
                       prompt=str(data["command"]), background=True, zone="terminal", action="Выполняет команду",
                       detail=str(data["command"]).split("\n", 1)[0][:90],
                       status=node.get("status") if node else "running")
        elif block.name in CRON and parent is None:
            if block.name == "ScheduleWakeup":
                delay = data.get("delaySeconds")
                due = time.time() + float(delay) if isinstance(delay, (int, float)) else None
                reg.upsert(self.sid, block.id, engine="claude", kind="cron", tool_use_id=block.id, name="Пробуждение",
                           description=data.get("reason") or "Агент вернётся к задаче", prompt=data.get("prompt"),
                           status="scheduled", background=True, due=due, zone="lounge", action="Ждёт времени")
            else:
                reg.upsert(self.sid, block.id, engine="claude", kind="cron", tool_use_id=block.id, name="Расписание",
                           description=f"{data.get('cron') or ''}{' · повтор' if data.get('recurring') else ''}".strip(),
                           prompt=data.get("prompt"), status="scheduled", background=True, zone="lounge",
                           action="По расписанию")
        elif block.name == "CronDelete" and parent is None:
            target = str(data.get("id") or "")
            node = reg.find(self.sid, task_id=target) if target else None
            if node is not None:
                reg.upsert(self.sid, node["id"], status="stopped", action="Удалено")

    def tool_result(self, tool_use_id: str, text: str, is_error: bool, extra: Any) -> None:
        """Результат вызова в ленте основного агента."""
        reg = self.reg
        node = reg.get(self.sid, tool_use_id) if reg is not None else None
        if node is None:
            return
        info = extra if isinstance(extra, dict) else {}
        if node.get("kind") == "shell":
            # Результат вызова Bash с run_in_background — это «запущено», а не конец команды:
            # конец придёт TaskNotification / TaskUpdated.
            if is_error:
                reg.upsert(self.sid, tool_use_id, status="failed", summary=clip(text, 2000))
            return
        if node.get("kind") == "cron":
            m = re.search(r"\b(?:id|ID)[:\s]+([\w-]{4,40})", text or "")
            reg.upsert(self.sid, tool_use_id, task_id=info.get("id") or (m.group(1) if m else None),
                       summary=clip(text, 2000), status="failed" if is_error else node.get("status"))
            return
        agent_id = info.get("agentId") or (_AGENT_ID.search(text or "") or [None, None])[1]
        fields: dict[str, Any] = {}
        if agent_id:
            fields["agent_id"] = agent_id
        if info.get("resolvedModel"):
            fields["model"] = info["resolvedModel"]
        if info.get("agentType"):
            fields["name"] = info["agentType"]
        if info.get("status") == "async_launched" and not is_error:
            fields.update(background=True, action="Работает в фоне", zone=node.get("zone") or "desk")
            if node.get("status") not in ("completed", "failed", "stopped"):
                fields["status"] = "running"
        else:
            usage = {"total_tokens": info.get("totalTokens"), "tool_uses": info.get("totalToolUseCount"),
                     "duration_ms": info.get("totalDurationMs")}
            if any(v is not None for v in usage.values()):
                fields["usage"] = usage
            fields.update(status="failed" if is_error else "completed", summary=clean_report(text))
        reg.upsert(self.sid, tool_use_id, **fields)

    # --- лента субагента ---
    def sub_assistant(self, msg: Any) -> None:
        reg = self.reg
        parent = msg.parent_tool_use_id
        if reg is None:
            return
        if reg.get(self.sid, parent) is None:
            reg.upsert(self.sid, parent, engine="claude", kind="agent", tool_use_id=parent)
        base = getattr(msg, "uuid", None) or uuid.uuid4().hex
        last = None
        for i, b in enumerate(msg.content or []):
            if isinstance(b, sdk.TextBlock) and b.text.strip():
                reg.add_item(self.sid, parent, {"kind": "text", "id": f"{base}:{i}", "text": b.text})
                last = ("desk", "Пишет ответ", "")
            elif isinstance(b, sdk.ThinkingBlock) and b.thinking.strip():
                reg.add_item(self.sid, parent, {"kind": "thinking", "id": f"{base}:{i}", "text": b.thinking})
                last = ("desk", "Размышляет", "")
            elif isinstance(b, sdk.ToolUseBlock):
                reg.add_item(self.sid, parent, {"kind": "tool", "id": b.id, "name": b.name,
                                                "input": b.input if isinstance(b.input, dict) else {}, "result": None})
                zone, action = zone_of(b.name)
                last = (zone, action, detail_of(b.name, b.input))
                if b.name in DELEGATE:
                    self.tool_use(b, parent=parent)
        if last:
            node = reg.get(self.sid, parent)
            if node and node.get("status") in ("running", "pending", "waiting"):
                reg.upsert(self.sid, parent, zone=last[0], action=last[1], detail=last[2])

    def sub_user(self, msg: Any) -> None:
        reg = self.reg
        parent = msg.parent_tool_use_id
        if reg is None:
            return
        if isinstance(msg.content, str):
            if msg.content.strip():
                reg.add_item(self.sid, parent, {"kind": "user", "id": getattr(msg, "uuid", None) or f"task:{parent}",
                                                "text": msg.content, "images": 0})
            return
        for b in msg.content or []:
            if isinstance(b, sdk.ToolResultBlock):
                text = result_text(b.content)
                reg.patch_item(self.sid, parent, b.tool_use_id, result={"text": text, "is_error": bool(b.is_error)})
                # вложенный субагент закончил
                if reg.get(self.sid, b.tool_use_id) is not None:
                    self.tool_result(b.tool_use_id, text, bool(b.is_error), None)
            elif isinstance(b, sdk.TextBlock) and b.text.strip():
                reg.add_item(self.sid, parent, {"kind": "user", "id": f"{getattr(msg, 'uuid', None) or uuid.uuid4().hex}",
                                                "text": b.text, "images": 0})

    # --- задачи CLI ---
    def task(self, msg: Any) -> None:
        reg = self.reg
        if reg is None:
            return
        node = reg.find(self.sid, task_id=msg.task_id)
        if isinstance(msg, sdk.TaskStartedMessage):
            ttype = msg.task_type or ""
            key = msg.tool_use_id or msg.task_id
            node = reg.get(self.sid, key) or node
            if node is None:
                is_agent = ttype in AGENT_TASKS or "agent" in ttype
                kind = "agent" if is_agent else "shell"
                name = {"local_bash": "Фоновая команда", "local_workflow": "Workflow",
                        "remote_agent": "Удалённый агент", "in_process_teammate": "Напарник"}.get(ttype, ttype or "Задача")
                owner = reg.find_item(self.sid, msg.tool_use_id) if msg.tool_use_id else None
                node = reg.upsert(self.sid, key, engine="claude", kind=kind, tool_use_id=msg.tool_use_id,
                                  parent=owner[0] if owner else None,
                                  name=name if kind == "shell" or ttype != "local_agent" else "субагент",
                                  description=msg.description or "", background=kind == "shell",
                                  zone="terminal" if kind == "shell" else "desk",
                                  action="Выполняет команду" if kind == "shell" else "Работает")
            fields: dict[str, Any] = {}
            if node.get("kind") == "agent" and node.get("status") in TERMINAL:
                # Законченного или прерванного субагента продолжили (SendMessage): он снова работает,
                # теперь в фоне, — иначе конец хода сразу пометил бы его завершённым.
                fields = {"status": "running", "background": True, "started": time.time(), "ended": None,
                          "summary": None, "zone": "desk", "action": "Продолжает работу", "detail": ""}
            reg.upsert(self.sid, node["id"], task_id=msg.task_id, can_stop=True,
                       description=node.get("description") or msg.description or "", **fields)
            return
        if node is None and getattr(msg, "tool_use_id", None):
            node = reg.get(self.sid, msg.tool_use_id)
        if node is None:
            return
        if isinstance(msg, sdk.TaskProgressMessage):
            fields = {"usage": dict(msg.usage) if msg.usage else node.get("usage")}
            if msg.last_tool_name and node.get("kind") == "agent":
                zone, action = zone_of(msg.last_tool_name)
                fields.update(zone=zone, action=action)
            if node.get("status") in ("running", "pending", "waiting"):
                reg.upsert(self.sid, node["id"], **fields)
            else:
                reg.upsert(self.sid, node["id"], usage=fields["usage"])
        elif isinstance(msg, sdk.TaskUpdatedMessage):
            status = (msg.patch or {}).get("status") or msg.status
            if status in STATUS:
                reg.upsert(self.sid, node["id"], status=STATUS[status])
        elif isinstance(msg, sdk.TaskNotificationMessage):
            fields = {"status": STATUS.get(msg.status, "completed")}
            if msg.summary and msg.summary.strip() != (node.get("description") or "").strip():
                fields["summary"] = msg.summary
            if msg.usage:
                fields["usage"] = dict(msg.usage)
            reg.upsert(self.sid, node["id"], **fields)

    # --- ход и процесс ---
    def end_turn(self, interrupted: bool) -> None:
        reg = self.reg
        if reg is None:
            return
        now = time.time()
        for node in reg.active(self.sid):
            if node.get("source") not in OWN_SOURCES and not node.get("background"):
                reg.upsert(self.sid, node["id"], status="stopped" if interrupted else "completed")
        for node in list(reg._load(self.sid).values()):
            if node.get("kind") == "cron" and node.get("status") == "scheduled" and node.get("due") and node["due"] < now:
                reg.upsert(self.sid, node["id"], status="completed", action="Сработало")

    def pending(self) -> list[dict]:
        """Работа, которая живёт только в процессе CLI: фоновые субагенты, команды, пробуждения.
        Поручения (delegation, team) идут в своих процессах и сюда не входят."""
        reg = self.reg
        if reg is None:
            return []
        return [node for node in reg._load(self.sid).values()
                if node.get("source") not in OWN_SOURCES and node.get("status") in LIVE]

    def close(self) -> None:
        """Процесс CLI завершился: его фоновые задачи и пробуждения тоже."""
        reg = self.reg
        if reg is None:
            return
        for node in self.pending():
            reg.upsert(self.sid, node["id"], status="stopped", action="Сессия закрыта")

    async def stop(self, node: dict) -> None:
        client = self.worker.client
        if not node.get("task_id") or client is None:
            raise ValueError("Этот исполнитель нельзя остановить отдельно — остановите весь ход")
        await client.stop_task(node["task_id"])
        reg = self.reg
        if reg is not None:
            reg.upsert(self.sid, node["id"], action="Останавливается")


class Loader:
    """Субагенты Claude с диска — для истории и после перезапуска."""

    def __init__(self):
        self._cache: dict[str, tuple[float, list[dict]]] = {}

    @staticmethod
    def _dirs(sid: str) -> list[Path]:
        try:
            return [p for p in _projects_dir().glob(f"*/{sid}/subagents") if p.is_dir()]
        except OSError:
            return []

    @staticmethod
    def parent_sessions(sids: set[str]) -> set[str]:
        return {p.parent.name for p in _projects_dir().glob("*/*/subagents")
                if p.parent.name in sids and next(p.glob("agent-*.meta.json"), None) is not None}

    def nodes_from_disk(self, sid: str) -> list[dict]:
        dirs = self._dirs(sid)
        if not dirs:
            return []
        try:
            stamp = max(d.stat().st_mtime for d in dirs)
        except OSError:
            return []
        cached = self._cache.get(sid)
        if cached and cached[0] == stamp:
            return cached[1]
        out = []
        for d in dirs:
            for meta_path in d.glob("agent-*.meta.json"):
                try:
                    meta = json.loads(meta_path.read_text("utf-8"))
                except (OSError, ValueError):
                    continue
                agent_id = meta_path.name.removeprefix("agent-").removesuffix(".meta.json")
                transcript = meta_path.with_name(f"agent-{agent_id}.jsonl")
                try:
                    st = transcript.stat()
                    started, ended = st.st_ctime, st.st_mtime
                except OSError:
                    started = ended = None
                out.append({"id": meta.get("toolUseId") or agent_id, "engine": "claude", "kind": "agent",
                            "tool_use_id": meta.get("toolUseId"), "agent_id": agent_id,
                            "name": meta.get("agentType") or "субагент", "description": meta.get("description") or "",
                            "background": meta.get("requestShape") == "background", "depth": meta.get("spawnDepth") or 1,
                            "status": "completed" if meta.get("finished") else "stopped",
                            "started": started, "ended": ended, "zone": "lounge",
                            "action": "Закончил" if meta.get("finished") else "Прерван", "detail": "",
                            "can_stop": False, "parent": None, "items": 0})
        self._cache[sid] = (stamp, out)
        return out

    def items_from_disk(self, sid: str, node: dict) -> list[dict]:
        agent_id = node.get("agent_id")
        if not agent_id:
            return []
        from . import sessinfo
        info = sessinfo.get_session_info(sid)
        try:
            msgs = sdk.get_subagent_messages(sid, agent_id, directory=info.cwd if info else None)
        except Exception:
            log.exception("Субагент %s/%s: не удалось прочитать транскрипт", sid, agent_id)
            return []
        # convert() пропускает сообщения с parent_tool_use_id — в транскрипте субагента это вложенные агенты.
        return convert(msgs)
