"""Исполнители режима оркестратора для любых пар движков: скрытые сессии OMNEX.

Ведущий раздаёт поручения инструментами assign и wait. Исполнитель — обычная сессия Claude, Codex или
API, которой нет в списках чатов: её события идут не подписчикам, а в узел реестра исполнителей ведущего.
"""

from __future__ import annotations

import asyncio
import copy
from dataclasses import dataclass, field
import hashlib
import hmac
import logging
from pathlib import Path
import secrets
import sys
import time
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import orchestrator
from .infrastructure.json_storage import read_json, save_json
from .activity import detail_of, zone_of
from .agents import clip
from .codex_app import codex_modes

log = logging.getLogger(__name__)
SERVER = "webapp_team"
WAIT = 1500          # сколько секунд держать вызов assign или wait
MAX_PARALLEL = 4     # одновременно работающих исполнителей у ведущего
MAX_TASKS = 8
STOP_TIMEOUT = 20
REPORT, REPORTS = 8000, 24000  # предел одного отчёта и всех отчётов ответа: иначе обрежется сам JSON
FEED = 60
WAITING = {"running": "Ещё работает, дождись его инструментом wait",
           "pending": "Ждёт свободного места, дождись его инструментом wait"}


class Task(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str
    prompt: str = Field(max_length=40_000)
    worker: str | None = None
    model: str | None = None

    @field_validator("title", mode="before")
    @classmethod
    def _short(cls, value):
        return value[:120] if isinstance(value, str) else value


class Call(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sid: str = Field(min_length=1, max_length=200)
    action: Literal["assign", "wait"]
    tasks: list[Task] = []


@dataclass(eq=False)
class Job:
    """Одно поручение исполнителю."""
    sid: str             # сессия исполнителя и id узла
    lead: str            # сессия-ведущий этого хода
    home: str            # сессия-ведущий, под которой лежит узел
    n: int
    title: str
    text: str
    cwd: str
    engine: str
    account: Any
    model: str | None
    revision: bool = False
    tag: str = field(default_factory=lambda: uuid.uuid4().hex[:8])  # id в ленте: у движков они повторяются между ходами
    changes: tuple | None = None  # (модель, режим, уровень сменился) — для живой сессии Claude
    status: str | None = None
    report: str = ""
    began: bool = False
    task: asyncio.Task | None = None
    reported: bool = False
    done: asyncio.Event = field(default_factory=asyncio.Event)
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    perms: set = field(default_factory=set)   # запросы разрешений, показанные у ведущего
    dirty: set = field(default_factory=set)   # элементы ленты с неотправленными дельтами
    flush: asyncio.TimerHandle | None = None


class Team:
    def __init__(self, mgr):
        self.mgr = mgr
        self.path = mgr.cfg.data_dir / "team.json"
        self.records: dict[str, dict] = read_json(self.path, {}) or {}
        self.secret = secrets.token_bytes(32)
        self.active: dict[str, Job] = {}       # исполнитель → незаконченное поручение
        self.runs: dict[str, list[Job]] = {}   # ведущий → поручения его хода
        self.closing: dict[str, asyncio.Task] = {}
        self.interrupted: set[str] = set()
        self.closed = False

    def is_worker(self, sid: str) -> bool:
        return sid in self.records

    def lead_of(self, sid: str) -> str | None:
        """Владелец исполнителя: общий чат или сессия-ведущий."""
        record = self.records.get(sid)
        return record["chat"] if record else None

    def token(self, sid: str) -> str:
        return hmac.new(self.secret, sid.encode("utf-8"), hashlib.sha256).hexdigest()

    def mcp_config(self, sid: str) -> dict:
        return {"type": "stdio", "command": sys.executable,
                "args": [str(Path(__file__).with_name("team_mcp.py"))],
                "env": {"WEBAPP_TEAM_URL": f"http://127.0.0.1:{getattr(self.mgr.cfg, 'port', 8787)}/api/team/agent",
                        "WEBAPP_TEAM_TOKEN": self.token(sid), "WEBAPP_TEAM_SID": sid}}

    def account_in_use(self, account_id: str) -> bool:
        return any(job.account.id == account_id for job in self.active.values())

    def engine_in_use(self, engine: str) -> bool:
        return any(job.engine == engine for job in self.active.values())

    # --- вызовы ведущего ---
    async def call(self, body: Call) -> dict:
        lead = body.sid
        parent = self.mgr.workers.get(lead)
        if (self.closed or parent is None or not parent.busy or parent.closing or lead in self.interrupted
                or self.is_worker(lead)):
            raise ValueError("Поручения можно раздавать только во время активного хода")
        prefs = self.mgr.prefs.get(lead)
        settings = orchestrator.active(prefs.get("orchestrator"))
        engine = self.mgr.engine_of(lead)
        if not settings or orchestrator.native(settings, engine, self.mgr.account_for(lead, engine).id):
            raise ValueError("Инструменты поручений доступны только в режиме оркестратора")
        if prefs["mode"] == "plan":
            raise ValueError("Режим планирования: опиши план. Поручения можно раздать, когда пользователь "
                             "выберет другой режим.")
        if body.action == "assign":
            jobs = self._assign(parent, settings, engine, prefs["mode"], body.tasks)
        else:
            jobs = [job for job in self.runs.get(lead, []) if not job.reported]
        if jobs:
            waiters = [asyncio.create_task(job.done.wait()) for job in jobs]
            try:
                await asyncio.wait(waiters, timeout=WAIT)
            finally:
                for waiter in waiters:
                    waiter.cancel()
        results = []
        for job in jobs:
            status = job.status or ("running" if job.task else "pending")
            job.reported = job.done.is_set()
            results.append({"worker": f"w{job.n}", "id": job.sid, "title": job.title, "status": status,
                            "model": job.model, "report": clip(job.report if job.done.is_set() else WAITING[status],
                                                               min(REPORT, REPORTS // len(jobs)))})
        return {"results": results}

    def _account(self, lead: str, lead_engine: str, settings: dict):
        engine = settings["engine"]
        if settings["account"]:
            return self.mgr.accounts.require_ready(settings["account"], engine)
        if engine == lead_engine:
            return self.mgr.account_for(lead, engine)
        return self.mgr.accounts.for_engine(engine)

    def _model(self, account, model: str) -> dict | None:
        """Описание модели из списка аккаунта; None — список ещё не загружен."""
        models = self.mgr.models_for(account)
        found = next((m for m in models if model in (m.get("value"), m.get("resolvedModel"))), None)
        if model == "default" or (models and found is None):
            names = ", ".join([m["value"] for m in models if m["value"] != "default"][:20])
            raise ValueError(f"Неизвестная модель «{model}». Доступные: {names}")
        return found

    def _assign(self, parent, settings: dict, lead_engine: str, mode: str, tasks: list[Task]) -> list[Job]:
        lead = parent.sid
        if not tasks or len(tasks) > MAX_TASKS:
            raise ValueError(f"В одном вызове должно быть от 1 до {MAX_TASKS} поручений")
        chat = self.mgr.conversations.owners.get(lead)
        owner = chat.sid if chat else lead
        mine = {f"w{r['n']}": sid for sid, r in self.records.items() if r["chat"] == owner}
        plan, seen = [], set()
        for task in tasks:  # сначала проверяется всё: при ошибке не запускается ничего
            if not task.title.strip() or not task.prompt.strip():
                raise ValueError("У поручения должны быть название и текст")
            sid = None
            if task.worker:
                sid = mine.get(task.worker.strip().lower())
                if sid is None:
                    raise ValueError(f"Неизвестный исполнитель «{task.worker}». Для нового не заполняй поле worker")
                worker = self.mgr.workers.get(sid)
                if sid in self.active or (worker is not None and worker.busy):
                    raise ValueError(f"Исполнитель {task.worker} занят: дождись его инструментом wait")
                if sid in seen:
                    raise ValueError(f"Исполнителю {task.worker} дано два поручения: объедини их")
                seen.add(sid)
            same = True
            if sid:
                engine = self.records[sid]["engine"]
                account = self.mgr.account_for(sid, engine)
                try:
                    same = (engine == settings["engine"]
                            and self._account(lead, lead_engine, settings).id == account.id)
                except ValueError:
                    same = False
            else:
                engine = settings["engine"]
                account = self._account(lead, lead_engine, settings)
            model = task.model or (settings["model"] if same else None)
            effort = (settings["effort"] or "default") if same else None
            if task.model:
                info = self._model(account, task.model)
                if effort and effort != "default" and info and effort not in (info.get("supportedEffortLevels") or ()):
                    effort = "default"
            plan.append((task, sid, engine, account, model, effort))

        jobs = []
        number = max((r["n"] for r in self.records.values() if r["chat"] == owner), default=0)
        children = self.mgr.agents.session_children(owner)
        codex_mode = mode if mode in codex_modes() else "acceptEdits"
        for task, sid, engine, account, model, effort in plan:
            revision, error, changes, previous = sid is not None, None, None, None
            worker_mode = codex_mode if engine == "codex" else mode
            if not revision:
                sid = str(uuid.uuid4())
                number += 1
                record = self.records[sid] = {"chat": owner, "n": number, "home": lead, "engine": engine,
                                              "account": account.id, "created": time.time()}
                try:
                    self.mgr.bind_default(sid, engine, account.id)
                    if engine != "claude":
                        getattr(self.mgr, engine).create(sid, parent.cwd)
                    self.mgr.prefs.set(sid, model=model, effort=effort, mode=worker_mode)
                except Exception as exc:
                    log.exception("Исполнитель %s: не удалось создать сессию", sid)
                    error = f"Не удалось создать сессию исполнителя: {exc}"
            else:
                record = self.records[sid]
                old = self.mgr.prefs.get(sid)
                self.mgr.prefs.set(sid, model=model, effort=effort, mode=worker_mode)
                new = self.mgr.prefs.get(sid)
                changes = (new["model"] if new["model"] != old["model"] else None,
                           new["mode"] if new["mode"] != old["mode"] else None, new["effort"] != old["effort"])
                if record["home"] not in children:
                    previous, record["home"] = record["home"], lead
            text = task.prompt
            if not record.get("briefed"):
                text = f"{orchestrator.WORKER_PROMPT}\n\n---\n\nПоручение «{task.title}»:\n\n{task.prompt}"
            job = Job(sid=sid, lead=lead, home=record["home"], n=record["n"], title=task.title, text=text,
                      cwd=parent.cwd, engine=engine, account=account, model=self.mgr.prefs.get(sid)["model"],
                      revision=revision, changes=changes)
            self._node(job, task.prompt, previous or job.home)
            jobs.append(job)
            self.active[sid] = job
            self.runs.setdefault(lead, []).append(job)
            if error:
                self._finish(job, "failed", error)
        save_json(self.path, self.records)
        self._pump(lead)
        return jobs

    # --- узел реестра ---
    def _node(self, job: Job, prompt: str, previous: str) -> None:
        reg = self.mgr.agents
        key = (job.home, job.sid)
        if job.revision and key not in reg.items:  # лента прошлых поручений не должна пропасть
            feed = copy.deepcopy((reg.get(previous, job.sid) or {}).get("feed") or [])
            reg.items[key] = feed
            reg.index[key] = {item["id"]: item for item in feed}
        # ended и summary upsert сам не сбрасывает, когда узел возвращается в работу
        reg.upsert(job.home, job.sid, source="team", engine=job.engine, kind="agent", name=f"Исполнитель {job.n}",
                   account_name=job.account.name, model=job.model, prompt=prompt, description=job.title,
                   status="pending", can_stop=True, action="Ждёт очереди", zone="meeting", detail="",
                   ended=None, summary=None)

    def _update(self, job: Job, **fields) -> None:
        self.mgr.agents.upsert(job.home, job.sid, **fields)

    # --- выполнение ---
    def _pump(self, lead: str) -> None:
        jobs = [job for job in self.active.values() if job.lead == lead]
        free = MAX_PARALLEL - sum(1 for job in jobs if job.task)
        for job in [j for j in jobs if not j.task and not j.stop.is_set()][:max(free, 0)]:
            self._update(job, status="running", action="Получает доработку" if job.revision else "Получает задачу")
            job.task = asyncio.create_task(self._run(job), name=f"team:{job.sid}")

    async def _run(self, job: Job) -> None:
        worker, sent, status, error = None, False, None, ""
        started = time.monotonic()
        try:
            if closing := self.closing.get(job.sid):
                await asyncio.shield(closing)
            live = self.mgr.workers.get(job.sid)
            if job.changes and job.engine == "claude" and live is not None:
                model, mode, effort_changed = job.changes
                if model or mode or effort_changed:
                    await live.apply_prefs(model, mode, effort_changed=effort_changed)
            send = asyncio.create_task(self.mgr.send(job.sid, job.text, job.cwd, _native=True))
            stop = asyncio.create_task(job.stop.wait())
            await asyncio.wait({send, stop}, return_when=asyncio.FIRST_COMPLETED)
            stop.cancel()
            if not send.done():  # остановили, пока сессия поднималась
                send.cancel()
                await asyncio.gather(send, return_exceptions=True)
            else:
                send.result()
                sent = True
                if record := self.records.get(job.sid):
                    record["briefed"] = True
                    save_json(self.path, self.records)
            worker = self.mgr.workers.get(job.sid)
            if sent and not job.stop.is_set():
                if worker is None:
                    raise RuntimeError("Сессия исполнителя не запустилась")
                await self._turn_end(job, worker)
        except Exception as exc:
            log.exception("Поручение исполнителю %s", job.sid)
            status, error = "failed", f"{type(exc).__name__}: {exc}"
        try:
            if job.stop.is_set():
                status = "stopped"
                await self._halt(job, self.mgr.workers.get(job.sid))
            self._finish(job, status, error, worker.items if sent and worker else [], time.monotonic() - started)
        except Exception as exc:  # вызов ведущего не должен зависнуть
            log.exception("Поручение исполнителю %s: не удалось завершить", job.sid)
            self._finish(job, "failed", f"{type(exc).__name__}: {exc}")

    @staticmethod
    def _idle(worker) -> bool:
        return (not worker.busy and worker.queue.empty()
                and getattr(worker, "pending_job", None) is None and getattr(worker, "held_job", None) is None)

    async def _turn_end(self, job: Job, worker) -> None:
        while not job.stop.is_set() and not worker.task.done():
            job.wake.clear()
            job.began = job.began or worker.busy
            if job.began and self._idle(worker):
                return
            try:
                await asyncio.wait_for(job.wake.wait(), 2)
            except TimeoutError:
                pass

    async def _halt(self, job: Job, worker) -> None:
        if worker is not None:
            try:
                async with asyncio.timeout(STOP_TIMEOUT):
                    await worker.stop()
                    while not self._idle(worker) and not worker.task.done():
                        await asyncio.sleep(.1)
            except Exception:
                log.warning("Исполнитель %s не остановился, закрываю процесс", job.sid, exc_info=True)
        await self.mgr.close_worker(job.sid)

    def _finish(self, job: Job, status: str | None, error: str = "", items: list = (), seconds: float = 0) -> None:
        if job.done.is_set():
            return
        self._flush(job)
        self._drop_perms(job)
        start = next((i for i in range(len(items) - 1, -1, -1) if items[i].get("kind") == "user"), -1)
        items = items[start + 1:]
        text = next((i["text"] for i in reversed(items) if i.get("kind") == "text" and (i.get("text") or "").strip()), "")
        results = [i for i in items if i.get("kind") == "result"]
        if status is None:
            status = "completed" if results and not results[-1].get("is_error") else "failed"
        if status == "completed":
            report = text or "Исполнитель завершился без текста."
        else:
            errors = [i.get("text") for i in items if i.get("kind") == "error"]
            errors += [e for r in results for e in r.get("errors") or []]
            parts = [clip(p, 2000) for p in (error, *errors) if p]
            if status == "stopped":
                parts.insert(0, "Поручение остановлено.")
            report = "\n\n".join([*parts, *([text] if text else [])]) or "Исполнитель завершился без результата."
        job.status, job.report = status, report

        keys = ["input_tokens", "output_tokens"]
        if job.engine == "claude":
            keys += ["cache_creation_input_tokens", "cache_read_input_tokens"]
        before = (self.mgr.agents.get(job.home, job.sid) or {}).get("usage") or {}
        spent = {"total_tokens": sum((r.get("usage") or {}).get(k) or 0 for r in results for k in keys),
                 "tool_uses": sum(1 for i in items if i.get("kind") == "tool"), "duration_ms": int(seconds * 1000)}
        feed = copy.deepcopy(self.mgr.agents.items.get((job.home, job.sid), [])[-FEED:])
        self._update(job, status=status, summary=report, can_stop=False, feed=feed,
                     usage={k: (before.get(k) or 0) + v for k, v in spent.items()})
        self.mgr.agents.flush()
        if self.active.get(job.sid) is job:
            del self.active[job.sid]
        job.done.set()
        self._pump(job.lead)

    # --- остановка и конец хода ---
    def _stop_jobs(self, jobs: list[Job]) -> None:
        jobs = [job for job in jobs if not job.done.is_set()]
        for job in jobs:  # сначала все пометки, чтобы освободившееся место не заняло следующее в очереди
            job.stop.set()
            job.wake.set()
            self._drop_perms(job)  # пока ход ведущего не сменился
        for job in jobs:
            if job.task is None:
                self._finish(job, "stopped")

    def interrupt(self, sid: str) -> None:
        if self.is_worker(sid):
            return
        self.interrupted.add(sid)
        self._stop_jobs([job for job in self.active.values() if job.lead == sid])

    def end_turn(self, sid: str) -> None:
        self.interrupted.discard(sid)
        jobs = self.runs.pop(sid, [])
        self._stop_jobs(jobs)
        # процессы исполнителей не держим: история на диске, для доработки сессия поднимется снова
        for other in {job.sid for job in jobs} - self.active.keys():
            if other in self.mgr.workers:
                task = self.closing[other] = asyncio.create_task(self.mgr.close_worker(other))
                task.add_done_callback(lambda _, key=other: self.closing.pop(key, None))

    async def stop(self, sid: str, node: dict) -> None:
        job = self.active.get(node["id"])
        if job is None or job.stop.is_set():
            raise ValueError("Исполнитель уже завершён")
        self._stop_jobs([job])
        await job.done.wait()

    async def close(self) -> None:
        self.closed = True
        for lead in list(self.runs):
            self.end_turn(lead)
        tasks = [job.task for job in self.active.values() if job.task]
        await asyncio.gather(*tasks, *self.closing.values(), return_exceptions=True)

    # --- события исполнителя ---
    def observe(self, sid: str, msg: dict) -> None:
        job = self.active.get(sid)
        if job is None or job.task is None or msg.get("type") != "event":
            return
        try:
            self._event(job, msg["ev"])
        except Exception:  # лента не должна ломать ход исполнителя
            log.exception("Исполнитель %s: событие", sid)

    @staticmethod
    def _trim(fields: dict) -> dict:
        """Копия элемента (или его изменения) для ленты узла."""
        fields = copy.deepcopy(fields)
        if fields.get("text"):
            fields["text"] = clip(fields["text"])
        if fields.get("result"):
            fields["result"]["text"] = clip(fields["result"].get("text"), 4000)
        return fields

    def _event(self, job: Job, ev: dict) -> None:
        op, reg = ev.get("op"), self.mgr.agents
        if op == "state":
            job.began = job.began or bool(ev.get("running"))
            job.wake.set()
        elif op == "add":
            item = ev["item"]
            kind = item.get("kind")
            if kind == "permission":
                self._permission(job, item)
            elif kind != "result" and (kind != "user" or job.revision):
                reg.add_item(job.home, job.sid, {**self._trim(item), "id": f"{job.tag}:{item['id']}"})
                self._action(job, item)
        elif op == "patch":
            if ev["id"] in job.perms:
                self._permission_patch(job, ev["id"], ev["set"])
                return
            item_id = f"{job.tag}:{ev['id']}"
            reg.patch_item(job.home, job.sid, item_id, **self._trim(ev["set"]))
            if "input" in ev["set"] and (item := reg.index.get((job.home, job.sid), {}).get(item_id)):
                self._action(job, item)
        elif op == "delta":
            job.dirty.add(ev["id"])
            if job.flush is None:
                job.flush = asyncio.get_running_loop().call_later(.3, self._flush, job)

    def _flush(self, job: Job) -> None:
        if job.flush is not None:
            job.flush.cancel()
            job.flush = None
        dirty, job.dirty = job.dirty, set()
        worker = self.mgr.workers.get(job.sid)
        for item_id in dirty:
            if worker is not None and (item := worker.index.get(item_id)):
                self.mgr.agents.patch_item(job.home, job.sid, f"{job.tag}:{item_id}", text=clip(item.get("text")))

    def _action(self, job: Job, item: dict) -> None:
        if job.perms:
            return
        if item.get("kind") == "tool":
            zone, action = zone_of(item.get("name") or "")
            self._update(job, action=action, zone=zone, detail=detail_of(item.get("name") or "", item.get("input")))
        elif item.get("kind") == "text":
            self._update(job, action="Пишет ответ", zone="desk", detail="")

    # --- разрешения ---
    def _permission(self, job: Job, item: dict) -> None:
        """Запрос исполнителя показывается в ленте ведущего: сессию исполнителя пользователь не видит."""
        lead = self.mgr.workers.get(job.lead)
        if lead is None:
            return
        job.perms.add(item["id"])
        lead._add({**item, "tool_use_id": None, "agent_id": job.sid,
                   "title": f"Исполнитель {job.n}: {item.get('title') or item.get('tool')}"})
        self._update(job, status="waiting", action="Ждёт разрешения", zone="reception")

    def _permission_patch(self, job: Job, item_id: str, fields: dict) -> None:
        if lead := self.mgr.workers.get(job.lead):
            lead._patch(item_id, **fields)
        if fields.get("state", "pending") != "pending":
            job.perms.discard(item_id)
            if not job.perms:
                self._update(job, status="running", action="Продолжает работу", zone="desk")

    def _drop_perms(self, job: Job) -> None:
        lead = self.mgr.workers.get(job.lead)
        for item_id in job.perms:
            if lead is not None:
                lead._patch(item_id, state="denied")
        job.perms.clear()

    def resolve(self, lead: str, token: str, choice: str, message: str | None, updated_input: dict | None) -> bool:
        for job in self.active.values():
            if job.lead == lead and f"perm:{token}" in job.perms and (worker := self.mgr.workers.get(job.sid)):
                return worker.resolve(token, choice, message, updated_input)
        return False
