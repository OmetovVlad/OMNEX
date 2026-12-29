"""Живая активность агентов для «Офиса»: кто чем занят во всех чатах и аккаунтах.

Трекер не вмешивается в работу воркеров: он читает те же события ленты, что уходят
подписчикам чата (Manager.publish), и сводит их в короткое состояние агента —
комната офиса, действие, субагенты, расход токенов и лимита за ход.
"""

from __future__ import annotations

import asyncio
import copy
import re
import time
from collections import deque
from pathlib import PurePath
from typing import Any

# Комнаты офиса. Порядок совпадает с картой на фронте.
ZONES = ("lounge", "desk", "library", "terminal", "web", "workshop", "meeting", "reception")

SHELL = {"Bash", "Shell", "PowerShell", "BashOutput", "KillShell", "KillBash", "Monitor"}
EDIT = {"Edit", "MultiEdit", "Write", "NotebookEdit", "Изменение файлов"}
READ = {"Read", "Grep", "Glob", "LS", "NotebookRead", "Skill", "ToolSearch"}
WEB = {"WebFetch", "WebSearch"}
DELEGATE = {"Task", "Agent"}
PLAN = {"TodoWrite", "ExitPlanMode", "EnterPlanMode", "TaskCreate", "TaskUpdate", "TaskList"}
ASK = {"AskUserQuestion"}

MAX_AGENTS = 60
FEED = 80
SUBAGENT_STALE = 180  # фоновый субагент без событий дольше этого считается завершённым


def zone_of(name: str) -> tuple[str, str]:
    """Инструмент → (комната, что делает агент)."""
    if name in SHELL:
        return "terminal", "Выполняет команду"
    if name in EDIT:
        return "desk", "Правит файлы"
    if name in READ:
        return "library", "Читает скилл" if name == "Skill" else "Изучает код"
    if name in WEB:
        return "web", "Ищет в интернете" if name == "WebSearch" else "Читает страницу"
    if name.startswith("mcp__webapp_browser__") or name.startswith("mcp__playwright") or "browser" in name.lower():
        return "web", "Работает в браузере"
    if name in DELEGATE:
        return "meeting", "Поручает субагенту"
    if name in PLAN:
        return "meeting", "Планирует"
    if name in ASK:
        return "reception", "Задаёт вам вопрос"
    if name.startswith("mcp__"):
        server = name.split("__")[1].removeprefix("claude_ai_") if name.count("__") >= 2 else "MCP"
        return "workshop", f"MCP · {server}"
    return "workshop", f"Инструмент {name}"


def _line(value: Any, limit: int = 90) -> str:
    text = str(value or "").strip().split("\n", 1)[0]
    return text[:limit] + "…" if len(text) > limit else text


def _file(value: Any) -> str:
    text = str(value or "")
    return PurePath(text.replace("\\", "/")).name or text if text else ""


_SHELL_WRAP = re.compile(r'^\s*"?[^"\n]*?(?:powershell|pwsh|cmd|bash)(?:\.exe)?"?\s+(?:-NoProfile\s+)?(?:-Command|-c|-lc|/c)\s+(.*)$', re.I | re.S)


def _unwrap_shell(command: Any) -> str:
    """Codex запускает команды через «powershell.exe -Command '…'» — в подписи нужна сама команда."""
    text = str(command or "")
    m = _SHELL_WRAP.match(text)
    if not m:
        return text
    inner = m.group(1).strip()
    if len(inner) > 1 and inner[0] == inner[-1] and inner[0] in "'\"":
        inner = inner[1:-1]
    return inner


def detail_of(name: str, data: Any) -> str:
    """Короткая подпись вызова: команда, файл, запрос. Без содержимого файлов и ответов."""
    if not isinstance(data, dict):
        return ""
    if name in SHELL:
        return _line(_unwrap_shell(data.get("command")) or data.get("description"))
    if name in ("Read", "Write", "Edit", "MultiEdit"):
        return _file(data.get("file_path"))
    if name == "NotebookEdit":
        return _file(data.get("notebook_path"))
    if name == "Изменение файлов":
        return _line(_file(data.get("file_path")))
    if name in ("Grep", "Glob"):
        return _line(data.get("pattern"), 60)
    if name == "WebFetch":
        return _line(data.get("url"))
    if name == "WebSearch":
        return _line(data.get("query"))
    if name in DELEGATE:
        return _line(data.get("description") or data.get("prompt"))
    if name == "Skill":
        return _line(data.get("skill"))
    if name in ASK:
        questions = data.get("questions") or [{}]
        return _line(questions[0].get("question") if isinstance(questions[0], dict) else "")
    if name.startswith("mcp__"):
        tool = name.split("__")[-1]
        action = data.get("action")
        return _line(f"{tool} · {action}" if isinstance(action, str) else tool)
    return ""


def quota_delta(before: dict | None, after: dict | None) -> list[dict]:
    """Сколько процентных пунктов окна лимита израсходовано между двумя замерами."""
    out = []
    for key, window in (after or {}).items():
        start = (before or {}).get(key) or {}
        used, base = window.get("utilization"), start.get("utilization")
        if not isinstance(used, (int, float)) or not isinstance(base, (int, float)):
            continue
        # Время сброса одного окна в разных ответах «плавает» на секунды; новое окно сдвигает его на часы.
        reset, base_reset = window.get("resetsAt"), start.get("resetsAt")
        same = not reset or not base_reset or abs(reset - base_reset) < 600
        delta = round((used - base) * 100, 2)
        out.append({"key": key, "name": window.get("name"), "delta": delta if same and delta >= 0 else None,
                    "used": round(used * 100, 1)})
    return out


class Agent:
    def __init__(self, sid: str):
        self.sid = sid
        self.child = sid
        self.engine = "claude"
        self.account: str | None = None
        self.model: str | None = None
        self.running = False
        self.phase = "idle"  # idle | thinking | writing | tool | waiting | done | error
        self.zone = "lounge"
        self.action = "Отдыхает"
        self.detail = ""
        self.since = time.time()
        self.updated = 0.0
        self.turn_started: float | None = None
        self.turn_tools = 0
        self.failed = False
        self.tools: dict[str, tuple[str, Any]] = {}  # открытые вызовы: id → (имя, input)
        self.perms: set[str] = set()
        self.subagents: dict[str, dict] = {}
        self.result: dict | None = None
        self.quota_before: dict | None = None
        self.quota_last: dict | None = None
        self.quota: list[dict] = []

    def public(self, subagents: list[dict] | None = None) -> dict:
        return {"sid": self.sid, "engine": self.engine, "account": self.account, "model": self.model,
                "running": self.running, "phase": self.phase, "zone": self.zone, "action": self.action,
                "detail": self.detail, "since": self.since, "updated": self.updated,
                "turnStarted": self.turn_started, "turnTools": self.turn_tools,
                "subagents": subagents if subagents is not None else [{"id": k, **v} for k, v in self.subagents.items()],
                "result": self.result, "quota": self.quota}


class Activity:
    def __init__(self, mgr: Any):
        self.mgr = mgr
        self.agents: dict[str, Agent] = {}
        self.feed: deque[dict] = deque(maxlen=FEED)
        self.windows: dict[str, dict] = {}  # последний известный лимит аккаунта
        for account, value in (getattr(mgr, "limits_by", None) or {}).items():
            if isinstance(value, dict) and isinstance(value.get("windows"), dict):
                self.windows[account] = copy.deepcopy(value["windows"])
        self._pending: set[str] = set()
        self._seq = 0  # номер события ленты: фронт по нему отбрасывает повторы после снимка
        self._events: dict[str, list[dict]] = {}
        self._sub_status: dict[tuple[str, str], str] = {}  # статусы исполнителей реестра: для ленты событий

    # --- привязка к чату и аккаунту ---
    def _agent(self, child: str) -> Agent:
        chat = self.mgr.conversations.owners.get(child)
        sid = chat.sid if chat else child
        agent = self.agents.get(sid)
        if agent is None:
            agent = self.agents[sid] = Agent(sid)
            self._trim()
        if agent.child != child or agent.account is None:
            agent.child = child
            try:
                agent.engine = self.mgr.engine_of(child)
                agent.account = self.mgr.account_for(child, agent.engine).id
            except (KeyError, ValueError, AttributeError):
                pass
        return agent

    def _trim(self) -> None:
        if len(self.agents) <= MAX_AGENTS:
            return
        idle = sorted((a for a in self.agents.values() if not a.running), key=lambda a: a.updated)
        for agent in idle[: len(self.agents) - MAX_AGENTS]:
            self.agents.pop(agent.sid, None)

    def _set(self, agent: Agent, phase: str, zone: str, action: str, detail: str = "") -> None:
        if (agent.phase, agent.zone, agent.action, agent.detail) != (phase, zone, action, detail):
            agent.since = time.time()
        agent.phase, agent.zone, agent.action, agent.detail = phase, zone, action, detail

    def _log(self, agent: Agent, text: str, kind: str = "info", zone: str | None = None, sub: str | None = None) -> None:
        self._seq += 1
        entry = {"id": self._seq, "at": time.time(), "sid": agent.sid, "engine": agent.engine, "account": agent.account,
                 "text": text, "kind": kind, "zone": zone or agent.zone, **({"sub": sub} if sub else {})}
        self.feed.append(entry)
        self._events.setdefault(agent.sid, []).append(entry)

    def _current(self, agent: Agent) -> None:
        """Что делает агент после закрытия вызова: следующий открытый вызов или размышление."""
        if agent.perms:
            self._set(agent, "waiting", "reception", "Ждёт вашего разрешения", agent.detail)
        elif agent.tools:
            name, data = list(agent.tools.values())[-1]
            zone, action = zone_of(name)
            self._set(agent, "tool", zone, action, detail_of(name, data))
        elif agent.running:
            self._set(agent, "thinking", "desk", "Размышляет")

    # --- события ленты ---
    def observe(self, child: str, msg: dict) -> None:
        try:
            if msg.get("type") != "event":
                return
            ev = msg.get("ev") or {}
            if ev.get("op") == "delta":
                return  # куски текста не меняют комнату; частота слишком высокая
            self._event(self._agent(child), ev)
        except Exception:  # трекер не должен ломать чат
            import logging
            logging.getLogger(__name__).exception("activity")

    def _event(self, agent: Agent, ev: dict) -> None:
        op = ev.get("op")
        changed = False
        if op == "state":
            if ev.get("model"):
                agent.model = ev["model"]
            running = bool(ev.get("running"))
            if running and not agent.running:
                self._start(agent)
                changed = True
            elif not running and agent.running:
                self._finish(agent)
                changed = True
        elif op == "add":
            changed = self._add(agent, ev.get("item") or {})
        elif op == "patch":
            changed = self._patch(agent, ev.get("id"), ev.get("set") or {})
        if changed:
            agent.updated = time.time()
            self._publish(agent)

    def _start(self, agent: Agent) -> None:
        agent.running = True
        agent.turn_started = time.time()
        agent.turn_tools = 0
        agent.failed = False
        agent.tools.clear()
        agent.perms.clear()
        agent.result = None
        agent.quota = []
        agent.quota_before = copy.deepcopy(self.windows.get(agent.account or ""))
        agent.quota_last = None
        self._set(agent, "thinking", "desk", "Взял задачу")
        self._log(agent, "Взял задачу", "start", "desk")

    def _finish(self, agent: Agent) -> None:
        agent.running = False
        agent.tools.clear()
        agent.perms.clear()
        now = time.time()
        agent.subagents = {k: v for k, v in agent.subagents.items() if now - v.get("updated", 0) < 60}
        if agent.quota_last:
            agent.quota = quota_delta(agent.quota_before, agent.quota_last)
        took = now - agent.turn_started if agent.turn_started else None
        if agent.failed:
            self._set(agent, "error", "lounge", "Закончил с ошибкой")
            self._log(agent, "Закончил с ошибкой", "error", "lounge")
        else:
            self._set(agent, "done", "lounge", "Закончил")
            spent = f" за {int(took // 60)} мин {int(took % 60)} с" if took and took >= 60 else f" за {int(took)} с" if took else ""
            self._log(agent, f"Закончил{spent}", "done", "lounge")

    def _add(self, agent: Agent, item: dict) -> bool:
        kind = item.get("kind")
        if kind == "tool":
            name, iid = str(item.get("name") or "?"), item.get("id")
            if item.get("result") is not None and not item.get("streaming"):
                return False  # Codex присылает уже завершённые элементы (поиск, план)
            agent.tools[iid] = (name, item.get("input"))
            agent.turn_tools += 1
            self._current(agent)
            self._log(agent, agent.action + (f": {agent.detail}" if agent.detail else ""), "tool", agent.zone)
            return True
        if kind == "permission":
            agent.perms.add(item.get("id"))
            self._set(agent, "waiting", "reception", "Ждёт вашего разрешения", _line(item.get("tool")))
            self._log(agent, f"Просит разрешение: {item.get('tool')}", "waiting", "reception")
            return True
        if kind in ("text", "thinking") and agent.running and not agent.tools and not agent.perms:
            self._set(agent, "writing" if kind == "text" else "thinking", "desk",
                      "Пишет ответ" if kind == "text" else "Размышляет")
            return True
        if kind == "result":
            agent.result = {"duration_ms": item.get("duration_ms"), "usage": item.get("usage"),
                            "is_error": bool(item.get("is_error"))}
            agent.failed = agent.failed or bool(item.get("is_error"))
            return True
        if kind == "error":
            agent.failed = True
            self._log(agent, _line(item.get("text"), 120), "error")
            return True
        return False

    def _patch(self, agent: Agent, iid: str | None, fields: dict) -> bool:
        if iid in agent.perms and fields.get("state") not in (None, "pending"):
            agent.perms.discard(iid)
            self._current(agent)
            return True
        if iid not in agent.tools:
            return False
        name, data = agent.tools[iid]
        if "input" in fields and fields["input"]:
            agent.tools[iid] = (name, fields["input"])
        if fields.get("result") is not None:
            agent.tools.pop(iid, None)
            if isinstance(fields["result"], dict) and fields["result"].get("is_error"):
                self._log(agent, f"Ошибка: {zone_of(name)[1].lower()}", "error", zone_of(name)[0])
        self._current(agent)
        return True

    # --- исполнители из реестра (agents.Registry): субагенты Claude и Codex, фоновые задачи ---
    def _subs(self, agent: Agent) -> list[dict]:
        reg = getattr(self.mgr, "agents", None)
        if reg is None:
            return []
        now, out = time.time(), []
        for node in reg._load(agent.child).values():
            active = node.get("status") in ("pending", "running", "waiting")
            recent = node.get("ended") and now - node["ended"] < 60
            if node.get("kind") == "cron" or not (active or recent):
                continue
            out.append({"id": node["id"], "type": node.get("name") or "субагент", "kind": node.get("kind"),
                        "status": node.get("status"), "action": node.get("action") or "",
                        "zone": node.get("zone") or "desk", "detail": node.get("detail") or "",
                        "updated": node.get("updated") or now, "description": node.get("description") or ""})
        return out

    def agents_changed(self, child: str) -> None:
        """Реестр исполнителей изменился: обновить агента в офисе и записать важное в ленту."""
        try:
            agent = self._agent(child)
            reg = getattr(self.mgr, "agents", None)
            if reg is not None:
                for node in reg._load(child).values():
                    key = (child, node["id"])
                    status, before = node.get("status"), self._sub_status.get(key)
                    if status == before:
                        continue
                    self._sub_status[key] = status
                    name = node.get("name") or "субагент"
                    label = "Фоновая команда" if node.get("kind") == "shell" else f"Субагент {name}"
                    if node.get("kind") == "cron":
                        continue
                    if before is None and status in ("running", "pending"):
                        self._log(agent, f"{label}: {node.get('description') or 'взял задачу'}"[:140], "sub", "meeting", sub=name)
                    elif status in ("completed", "failed", "stopped") and before is not None:
                        text = ({"completed": "завершилась", "failed": "завершилась с ошибкой", "stopped": "остановлена"}
                                if node.get("kind") == "shell" else
                                {"completed": "закончил", "failed": "закончил с ошибкой", "stopped": "остановлен"})[status]
                        self._log(agent, f"{label} {text}", "done" if status == "completed" else "error", "meeting", sub=name)
            agent.updated = time.time()
            self._publish(agent)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("activity agents")

    # --- лимиты ---
    def quota_sample(self, child: str, windows: dict | None) -> None:
        """Свежий замер лимита аккаунта: из ответа CLI Claude или журнала Codex."""
        if not windows:
            return
        agent = self._agent(child)
        if agent.account:
            merged = {**self.windows.get(agent.account, {}), **copy.deepcopy(windows)}
            self.windows[agent.account] = merged
        if agent.running:
            if agent.quota_before is None:
                agent.quota_before = copy.deepcopy(windows)
            agent.quota_last = copy.deepcopy(self.windows.get(agent.account or "", windows))
            agent.quota = quota_delta(agent.quota_before, agent.quota_last)

    # --- рассылка ---
    def _publish(self, agent: Agent) -> None:
        if agent.sid in self._pending:
            return
        self._pending.add(agent.sid)
        try:
            asyncio.get_running_loop().call_later(0.12, self._flush, agent.sid)
        except RuntimeError:
            self._flush(agent.sid)

    def _flush(self, sid: str) -> None:
        self._pending.discard(sid)
        agent = self.agents.get(sid)
        events = self._events.pop(sid, [])
        if agent is not None:
            self.mgr._publish_all({"type": "activity", "agent": agent.public(self._subs(agent)), "events": events})

    def snapshot(self) -> dict:
        now = time.time()
        team = getattr(self.mgr, "team", None)
        for sid, worker in list(self.mgr.workers.items()):
            if team and team.is_worker(sid):  # скрытая сессия исполнителя
                continue
            agent = self._agent(sid)
            if not agent.updated:
                agent.updated = getattr(worker, "started_turn", 0) or now
        for agent in self.agents.values():
            agent.subagents = {k: v for k, v in agent.subagents.items()
                               if agent.running or now - v.get("updated", 0) < SUBAGENT_STALE}
        return {"now": now, "agents": [a.public(self._subs(a)) for a in self.agents.values()], "feed": list(self.feed)}
