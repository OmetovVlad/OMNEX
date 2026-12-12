"""Scenario runs: persistent state machine driven by the server.

A run is a JSON document (data/scenarios/runs/<id>.json) saved after every transition. One asyncio task
drives each active run; after a restart drivers resume from the saved step. User decisions arrive through
`act()` and wake the waiting driver.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any

from . import gitflow, linear, model, templates
from .stand import Stands

log = logging.getLogger(__name__)

TERMINAL = ("done", "failed", "cancelled", "skipped")
OCCUPYING_WAITS = ("ci", "limits", "port")
MAX_EVENTS = 400
MAX_STEPS = 400
KEEP_RUNS = 400
USER_ACTIONS = ("approve", "rework", "answer", "retry", "skip", "cancel", "more", "stand_start", "stand_stop")


class Cancelled(Exception):
    """The user cancelled the run."""


def _atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:6]}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, path)


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default


def slug(text: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-.")
    return value[:60] or "project"


class Scenarios:
    def __init__(self, cfg, mgr):
        self.cfg, self.mgr = cfg, mgr
        self.root = cfg.data_dir / "scenarios"
        self.runs_dir = self.root / "runs"
        self.workspaces = cfg.data_dir / "workspaces" / "scenarios"
        self.root.mkdir(parents=True, exist_ok=True)
        self.items: list[dict] = _read(self.root / "scenarios.json", [])
        self.runs: dict[str, dict] = {}
        for path in sorted(self.runs_dir.glob("run_*.json"), key=lambda p: p.stat().st_mtime)[-KEEP_RUNS:]:
            run = _read(path, None)
            if isinstance(run, dict) and run.get("id"):
                self.runs[run["id"]] = run
        self.poll_state: dict = _read(self.root / "linear-state.json", {})
        self.tasks: dict[str, asyncio.Task] = {}
        self.signals: dict[str, asyncio.Event] = {}
        self.responses: dict[str, tuple[str, str]] = {}
        self.stands = Stands(self.root / "logs")
        self.loop_task: asyncio.Task | None = None
        self.polling: set[str] = set()
        self.closed = False
        self.viewer: dict | None = None
        self.loop: asyncio.AbstractEventLoop | None = None

    # --- persistence & publishing -----------------------------------------------------------------

    def _publish(self, msg: dict) -> None:
        """Publishes to WebSocket clients from the event loop or from a worker thread."""
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if self.loop is not None and running is not self.loop:
            self.loop.call_soon_threadsafe(self.mgr.publish_all, msg)
        else:
            self.mgr.publish_all(msg)

    def _save_items(self) -> None:
        _atomic(self.root / "scenarios.json", self.items)
        self._publish({"type": "scenarios_changed"})

    def save(self, run: dict, publish: bool = True) -> None:
        run["updated"] = time.time()
        run["events"] = run["events"][-MAX_EVENTS:]
        run["steps"] = run["steps"][-MAX_STEPS:]
        _atomic(self.runs_dir / f"{run['id']}.json", run)
        if publish:
            self._publish({"type": "scenario_run", "run": self.summary(run)})

    def _save_poll(self) -> None:
        _atomic(self.root / "linear-state.json", self.poll_state)

    def event(self, run: dict, text: str, level: str = "info") -> None:
        run["events"].append({"at": time.time(), "level": level, "text": str(text)[:4000]})
        (log.warning if level == "error" else log.info)("Сценарий %s: %s", run["id"], text)

    @staticmethod
    def summary(run: dict) -> dict:
        out = {k: v for k, v in run.items() if k not in ("events", "steps", "snapshot", "feedback", "visits", "asking",
                                                           "extra_visits", "sessions", "pending", "session_access")}
        out["steps"] = [{k: s.get(k) for k in ("step", "title", "status", "outcome")} for s in run["steps"][-60:]]
        return out

    def public(self, run: dict) -> dict:
        out = {k: v for k, v in run.items() if k not in ("snapshot", "pending")}
        return copy.deepcopy(out)

    # --- scenarios CRUD -------------------------------------------------------------------------

    def get(self, scenario_id: str) -> dict:
        found = next((s for s in self.items if s["id"] == scenario_id), None)
        if found is None:
            raise KeyError(scenario_id)
        return found

    def _check_cwd(self, cwd: str) -> None:
        from ..config import norm_path
        path = norm_path(cwd)
        if not self.cfg.path_allowed(path) or not os.path.isdir(path):
            raise model.Invalid("Папка проекта не существует или не разрешена")
        if not gitflow.is_repo(path):
            raise model.Invalid("Папка проекта — не Git-репозиторий")

    def list(self) -> dict:
        runs = sorted(self.runs.values(), key=lambda r: r["created"], reverse=True)
        scenarios = []
        for item in self.items:
            state = self.poll_state.get(item["id"], {})
            mine = [r for r in runs if r["scenario"] == item["id"]]
            interval = (item.get("trigger") or {}).get("interval", 5) * 60
            scenarios.append({**item, "status": {
                "last_poll": state.get("last_poll"), "error": state.get("error"),
                "next_poll": (state.get("last_poll") or time.time()) + interval if item.get("enabled") and item.get("trigger") else None,
                "active": sum(1 for r in mine if r["status"] not in TERMINAL),
                "waiting": sum(1 for r in mine if r.get("attention"))}})
        return {"scenarios": scenarios, "templates": templates.catalog(),
                "runs": [self.summary(r) for r in runs[:200]],
                "waiting": sum(1 for r in runs if r.get("attention"))}

    def create(self, template: str | None = None, data: dict | None = None) -> dict:
        if template:
            data = templates.build(template)
        if not data:
            raise model.Invalid("Нужен шаблон или описание сценария")
        data = {**data, "id": "", "created": 0, "enabled": False}
        data.pop("status", None)
        scenario = model.validate(data)
        if scenario["project"]["cwd"]:
            try:
                self._check_cwd(scenario["project"]["cwd"])
            except model.Invalid:
                if not template:
                    raise
                scenario["project"]["cwd"] = ""  # the folder of the template does not exist on this PC
        self.items.append(scenario)
        self._save_items()
        return scenario

    def update(self, scenario_id: str, data: dict) -> dict:
        current = self.get(scenario_id)
        data = {**data, "id": scenario_id, "created": current["created"]}
        data.pop("status", None)
        scenario = model.validate(data, check_cwd=self._check_cwd if data.get("enabled") or data.get("project", {}).get("cwd") else None)
        trigger_changed = json.dumps(current.get("trigger"), sort_keys=True) != json.dumps(scenario.get("trigger"), sort_keys=True)
        if scenario["enabled"] and (not current["enabled"] or trigger_changed):
            if not scenario["project"]["cwd"]:
                raise model.Invalid("Выберите папку проекта перед включением")
            # A freshly enabled comment trigger answers only new comments.
            state = self.poll_state.setdefault(scenario_id, {})
            if (scenario.get("trigger") or {}).get("kind") == "linear_comments":
                state["since"] = linear.iso_now()
            state.pop("error", None)
            state["last_poll"] = None
            self._save_poll()
        self.items[self.items.index(current)] = scenario
        self._save_items()
        return scenario

    def set_enabled(self, scenario_id: str, enabled: bool) -> dict:
        current = self.get(scenario_id)
        return self.update(scenario_id, {**current, "enabled": enabled})

    async def delete(self, scenario_id: str) -> None:
        current = self.get(scenario_id)
        for run in list(self.runs.values()):
            if run["scenario"] == scenario_id and run["status"] not in TERMINAL:
                await self.cancel(run["id"], "Сценарий удалён")
        self.items.remove(current)
        self.poll_state.pop(scenario_id, None)
        self._save_poll()
        self._save_items()

    # --- runs ---------------------------------------------------------------------------------------

    def run(self, run_id: str) -> dict:
        found = self.runs.get(run_id)
        if found is None:
            raise KeyError(run_id)
        return found

    def active_for_issue(self, scenario_id: str, issue_id: str) -> dict | None:
        return next((r for r in self.runs.values() if r["scenario"] == scenario_id and r["status"] not in TERMINAL
                     and (r.get("issue") or {}).get("id") == issue_id), None)

    async def start(self, scenario_id: str, *, issue: str | None = None, text: str | None = None,
                    trigger: dict | None = None, issue_data: dict | None = None) -> dict:
        scenario = self.get(scenario_id)
        if not scenario["project"]["cwd"]:
            raise model.Invalid("В сценарии не выбрана папка проекта")
        await asyncio.to_thread(self._check_cwd, scenario["project"]["cwd"])
        uses_linear = bool(scenario.get("trigger")) or any(s["type"] in ("linear", "wait_reply") for s in scenario["steps"])
        issue = (issue or "").strip()
        found = issue_data
        if issue and found is None:
            try:
                found = await asyncio.to_thread(linear.issue, issue)
            except linear.LinearError as exc:
                raise model.Invalid(str(exc)) from None
        if found is None and not (text or "").strip():
            raise model.Invalid("Укажите задачу Linear" if uses_linear else "Опишите задачу")
        if found is None and uses_linear:
            raise model.Invalid("Этому сценарию нужна задача Linear (например, SL-123)")
        if found and self.active_for_issue(scenario_id, found["id"]):
            raise model.Invalid(f"По задаче {found['identifier']} уже идёт прогон этого сценария")
        queued = sum(1 for r in self.runs.values() if r["scenario"] == scenario_id and r["status"] == "queued")
        if queued >= scenario["limits"]["max_queue"]:
            raise model.Invalid("Очередь сценария заполнена")
        now = time.time()
        title = f"{found['identifier']} · {found['title']}" if found else (text or "").strip().splitlines()[0][:120]
        run = {
            "id": f"run_{uuid.uuid4().hex[:12]}", "scenario": scenario_id, "scenario_name": scenario["name"],
            "status": "queued", "title": title, "issue": found and {k: v for k, v in found.items() if k != "comment_list"},
            "input": {"text": text.strip()} if text and text.strip() else None,
            "trigger": trigger or {"kind": "manual"}, "created": now, "started": None, "ended": None, "updated": now,
            "current": scenario["steps"][0]["id"], "branch": None, "workspace": None, "base_sha": None,
            "wait": None, "steps": [], "events": [], "stand": None, "usage": {"tokens": 0}, "attention": False,
            "viewer": None, "feedback": "", "visits": {}, "extra_visits": {}, "sessions": {},
            "snapshot": copy.deepcopy(scenario),
        }
        self.event(run, "Прогон создан" + (f" по задаче {found['identifier']}" if found else "")
                   + (f" ({run['trigger']['kind']})" if run["trigger"]["kind"] != "manual" else " вручную"))
        self.runs[run["id"]] = run
        if found and run["trigger"]["kind"] == "linear_issues":
            memory = self.poll_state.setdefault(scenario_id, {}).setdefault("issues", {})
            memory[found["id"]] = {"run": run["id"], "state_end": None, "identifier": found["identifier"]}
            self._save_poll()
        self.save(run)
        self._prune()
        self._schedule()
        return run

    def _prune(self) -> None:
        finished = sorted((r for r in self.runs.values() if r["status"] in TERMINAL), key=lambda r: r["created"])
        for run in finished[:max(0, len(self.runs) - KEEP_RUNS)]:
            self.runs.pop(run["id"], None)

    async def remove(self, run_id: str) -> None:
        run = self.run(run_id)
        if run["status"] not in TERMINAL:
            raise model.Invalid("Сначала остановите прогон")
        self.runs.pop(run_id, None)
        for sid in run.get("sessions", {}).values():
            self.mgr.session_overrides.pop(sid, None)
        (self.runs_dir / f"{run_id}.json").unlink(missing_ok=True)
        (self.root / "logs" / f"{run_id}-stand.log").unlink(missing_ok=True)
        shutil.rmtree(self.root / "artifacts" / run_id, ignore_errors=True)
        self._publish({"type": "scenarios_changed"})

    def session_links(self) -> dict[str, dict]:
        """Step session → its run, for marking sessions in /api/sessions (built once per request)."""
        links: dict[str, dict] = {}
        for run in self.runs.values():
            link = {"run": run["id"], "name": run["title"]}
            for sid in run.get("sessions", {}).values():
                links[sid] = link
            for step in run["steps"]:
                if step.get("sid"):
                    links[step["sid"]] = link
        return links

    def session_link(self, sid: str) -> dict | None:
        return self.session_links().get(sid)

    # --- user actions -----------------------------------------------------------------------------

    async def act(self, run_id: str, action: str, text: str | None = None) -> dict:
        run = self.run(run_id)
        text = (text or "").strip()
        if action not in USER_ACTIONS:
            raise model.Invalid("Неизвестное действие")
        if run["status"] in TERMINAL:
            raise model.Invalid("Прогон уже завершён")
        if action == "cancel":
            await self.cancel(run_id, "Отменено пользователем")
            return run
        wait = run.get("wait")
        if not wait or action not in wait.get("actions", []):
            raise model.Invalid("Сейчас это действие недоступно")
        if action in ("rework", "answer") and not text:
            raise model.Invalid("Напишите комментарий")
        self.responses[run_id] = (action, text)
        self.signals.setdefault(run_id, asyncio.Event()).set()
        return run

    async def cancel(self, run_id: str, reason: str) -> None:
        run = self.run(run_id)
        if run["status"] in TERMINAL:
            return
        run["status"] = "cancelled"
        run["wait"], run["attention"] = None, False
        self.event(run, reason, "warn")
        for sr in run["steps"]:
            if sr["status"] in ("running", "waiting"):
                sr.update(status="failed", outcome="cancelled", ended=time.time())
                if sr.get("sid"):
                    try:
                        await self.mgr.stop(sr["sid"])
                    except Exception:
                        log.exception("Остановка сессии %s", sr["sid"])
        task = self.tasks.get(run_id)
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await self._finish(run, "cancelled")

    async def wait_user(self, run: dict, wait: dict) -> tuple[str, str]:
        """Pauses the run until the user picks one of wait['actions']."""
        wait = {"text": "", "edit": None, "sid": None, "until": None, **wait, "since": time.time(), "user": True}
        if "cancel" not in wait["actions"]:
            wait["actions"] = [*wait["actions"], "cancel"]
        run.update(status="waiting", wait=wait, attention=True)
        self.save(run)
        self._publish({"type": "scenario_attention", "run": run["id"], "title": run["title"], "text": wait["title"]})
        event = self.signals.setdefault(run["id"], asyncio.Event())
        while True:
            event.clear()
            if run["id"] in self.responses:
                break
            await event.wait()
            if run["id"] in self.responses:
                break
        action, text = self.responses.pop(run["id"])
        run.update(status="running", wait=None, attention=False)
        self.save(run)
        return action, text

    def set_wait(self, run: dict, wait: dict | None) -> None:
        """Non-blocking wait shown in the UI (CI, limits, permission, port…)."""
        if wait is None:
            if run.get("wait") and run["wait"].get("soft"):
                run.update(status="running", wait=None, attention=False)
                self.save(run)
            return
        wait = {"text": "", "edit": None, "sid": None, "until": None, "actions": [], **wait, "soft": True,
                "since": (run.get("wait") or {}).get("since") if (run.get("wait") or {}).get("kind") == wait["kind"] else time.time()}
        wait["since"] = wait["since"] or time.time()
        if "cancel" not in wait["actions"]:
            wait["actions"] = [*wait["actions"], "cancel"]
        changed = run.get("wait") != wait
        run.update(status="waiting", wait=wait, attention=bool(wait.get("user")))
        if changed:
            self.save(run)

    def poll_response(self, run: dict) -> tuple[str, str] | None:
        """Response to a non-blocking wait, if the user acted."""
        if run["id"] in self.responses:
            return self.responses.pop(run["id"])
        return None

    async def sleep(self, run: dict, seconds: float) -> None:
        """Sleeps, waking early when the user acts."""
        event = self.signals.setdefault(run["id"], asyncio.Event())
        event.clear()
        if run["id"] in self.responses:
            return
        try:
            await asyncio.wait_for(event.wait(), seconds)
        except (TimeoutError, asyncio.TimeoutError):
            pass

    # --- scheduling ---------------------------------------------------------------------------------

    @staticmethod
    def occupies(run: dict) -> bool:
        return run["status"] == "running" or (run["status"] == "waiting" and (run.get("wait") or {}).get("kind") in OCCUPYING_WAITS)

    def busy(self, scenario_id: str, exclude: str | None = None) -> int:
        return sum(1 for r in self.runs.values() if r["scenario"] == scenario_id and r["id"] != exclude
                   and self.occupies(r) and r["id"] in self.tasks)

    def _schedule(self) -> None:
        if self.closed:
            return
        for run in sorted(self.runs.values(), key=lambda r: r["created"]):
            if run["status"] == "queued" and run["id"] not in self.tasks:
                scenario = run["snapshot"]
                if self.busy(run["scenario"]) < scenario["limits"]["max_parallel"]:
                    run["status"] = "running"
                    run["started"] = run["started"] or time.time()
                    self.save(run)
                    self._spawn(run)

    def _spawn(self, run: dict) -> None:
        task = asyncio.create_task(self._drive(run), name=f"scenario:{run['id']}")
        self.tasks[run["id"]] = task

        def done(t: asyncio.Task, run_id=run["id"]) -> None:
            if self.tasks.get(run_id) is t:
                self.tasks.pop(run_id, None)
            if not self.closed:
                self._schedule()
        task.add_done_callback(done)

    async def slot(self, run: dict) -> None:
        """Waits until the scenario has a free slot for active work (agents)."""
        limit = run["snapshot"]["limits"]["max_parallel"]
        while self.busy(run["scenario"], exclude=run["id"]) >= limit:
            self.set_wait(run, {"kind": "queue", "step": run["current"], "title": "Ждёт свободного места в очереди сценария",
                                "user": False, "actions": []})
            await self.sleep(run, 5)
        if (run.get("wait") or {}).get("kind") == "queue":
            self.set_wait(run, None)

    def start_loop(self) -> None:
        self.loop = asyncio.get_running_loop()
        for run in self.runs.values():
            for sid in run.get("sessions", {}).values():
                self._register_session(run, sid, run.get("session_access", {}).get(sid, "write"))
        for run in sorted(self.runs.values(), key=lambda r: r["created"]):
            if run["status"] in ("running", "waiting"):
                self.event(run, "Сервер перезапущен — прогон продолжается")
                if run.get("wait") and not run["wait"].get("user"):
                    run["wait"] = None
                run["status"] = "running" if not (run.get("wait") or {}).get("user") else "waiting"
                self.save(run)
                self._spawn(run)
        self._schedule()
        self.loop_task = asyncio.create_task(self._loop(), name="scenarios:loop")

    async def shutdown(self) -> None:
        self.closed = True
        if self.loop_task:
            self.loop_task.cancel()
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, *(t for t in [self.loop_task] if t), return_exceptions=True)
        await self.stands.close()

    async def _loop(self) -> None:
        while not self.closed:
            try:
                self._schedule()
                await self._poll_triggers()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Цикл сценариев")
            await asyncio.sleep(15)

    # --- driver ---------------------------------------------------------------------------------------

    def step_def(self, run: dict, step_id: str) -> dict:
        found = next((s for s in run["snapshot"]["steps"] if s["id"] == step_id), None)
        if found is None:
            raise RuntimeError(f"В сценарии нет шага «{step_id}»")
        return found

    def next_in_order(self, run: dict, step_id: str) -> str | None:
        ids = [s["id"] for s in run["snapshot"]["steps"]]
        index = ids.index(step_id)
        return ids[index + 1] if index + 1 < len(ids) else None

    def context(self, run: dict) -> dict:
        steps: dict[str, dict] = {}
        for sr in run["steps"]:
            steps[sr["step"]] = {"output": sr.get("output", ""), "outcome": sr.get("outcome"), "data": sr.get("data", {}),
                                 "sid": sr.get("sid"), "visits": run["visits"].get(sr["step"], 0)}
        issue = dict(run.get("issue") or {})
        return {"issue": issue, "trigger": run.get("trigger") or {}, "input": run.get("input") or {},
                "project": run["snapshot"]["project"], "branch": run.get("branch") or "", "workspace": run.get("workspace") or "",
                "base_sha": run.get("base_sha") or "", "viewer": run.get("viewer") or {}, "steps": steps,
                "feedback": run.get("feedback") or "", "run": {"id": run["id"], "visits": dict(run["visits"])},
                "commits": run.get("commits") or "",
                "scenario": {"name": run["scenario_name"]}}

    def resolve(self, step: dict, outcome: str) -> str:
        target = step.get("on", {}).get(outcome)
        if target:
            return target
        if outcome == "cancelled":
            return "@cancel"
        return "@ask" if outcome in model.FAIL_OUTCOMES else "@next"

    async def _drive(self, run: dict) -> None:
        from . import steps as executors
        try:
            if run.get("viewer") is None and linear.configured():
                try:
                    self.viewer = self.viewer or await asyncio.to_thread(linear.viewer)
                    run["viewer"] = {"id": self.viewer["id"], "name": self.viewer.get("displayName") or self.viewer.get("name"),
                                     "full_name": self.viewer.get("name")}
                except linear.LinearError as exc:
                    self.event(run, f"Linear: {exc}", "warn")
            while True:
                if run["status"] in TERMINAL:
                    await self._finish(run, run["status"])
                    return
                step_id = run["current"]
                if not step_id:
                    await self._finish(run, "done")
                    return
                step = self.step_def(run, step_id)
                if run.get("asking"):
                    asking = run["asking"]
                    sr = next((x for x in run["steps"] if x["key"] == asking["key"]), None) or self._new_step(run, step)
                    target = await self._ask(run, step, sr, asking["outcome"])
                    if target is not None:
                        self._goto(run, step, asking["outcome"], target)
                    continue
                last = run["steps"][-1] if run["steps"] else None
                resume = last if last and last["step"] == step_id and last["status"] in ("running", "waiting") else None
                if resume is None:
                    visits = run["visits"].get(step_id, 0)
                    limit = step["max_visits"] + run["extra_visits"].get(step_id, 0)
                    if visits >= limit:
                        action, _ = await self.wait_user(run, {
                            "kind": "visits", "step": step_id, "title": f"Шаг «{step['title']}» повторился {visits} раз",
                            "text": "Сценарий исчерпал лимит заходов в этот шаг — похоже, цикл не сходится. "
                                    "Посмотрите последние результаты и решите: дать ещё один круг, пропустить шаг или отменить прогон.",
                            "actions": ["more", "skip"]})
                        if action == "more":
                            run["extra_visits"][step_id] = run["extra_visits"].get(step_id, 0) + 1
                            continue
                        self._goto(run, step, "skipped", self.next_in_order(run, step_id) or None)
                        continue
                    if step.get("when") and not await asyncio.to_thread(
                            model.evaluate, step["when"], self.context(run), run.get("workspace")):
                        sr = self._new_step(run, step)
                        sr.update(status="skipped", outcome="skipped", ended=time.time(), output="Условие не выполнено: " + step["when"])
                        self._goto(run, step, "skipped")
                        continue
                    run["visits"][step_id] = visits + 1
                    sr = self._new_step(run, step)
                else:
                    sr = resume
                self.save(run)
                try:
                    outcome = await executors.execute(self, run, step, sr, resumed=resume is not None)
                except (Cancelled, asyncio.CancelledError):
                    raise
                except Exception as exc:
                    log.exception("Шаг %s прогона %s", step_id, run["id"])
                    sr["output"] = (sr.get("output") or "") + f"\n\nОшибка: {exc}"
                    outcome = "error"
                sr.update(status="failed" if outcome in model.FAIL_OUTCOMES else "done", outcome=outcome, ended=time.time())
                self.event(run, f"{step['title']}: {outcome}", "warn" if outcome in model.FAIL_OUTCOMES else "info")
                target = self.resolve(step, outcome)
                if target == "@ask":
                    self.save(run)
                    target = await self._ask(run, step, sr, outcome)
                    if target is None:
                        continue
                self._goto(run, step, outcome, target)
        except (Cancelled, asyncio.CancelledError):
            if run["status"] not in TERMINAL and not self.closed:
                await self._finish(run, "cancelled")
            raise
        except Exception as exc:
            log.exception("Прогон %s", run["id"])
            self.event(run, f"Внутренняя ошибка: {exc}", "error")
            await self._finish(run, "failed")

    def _new_step(self, run: dict, step: dict) -> dict:
        visit = run["visits"].get(step["id"], 0)
        sr = {"key": f"{step['id']}#{len(run['steps']) + 1}", "step": step["id"], "type": step["type"], "title": step["title"],
              "visit": max(visit, 1), "status": "running", "outcome": None, "started": time.time(), "ended": None,
              "sid": None, "engine": "claude" if step["type"] == "agent" else None, "output": "", "data": {}, "tokens": 0}
        run["steps"].append(sr)
        return sr

    def _goto(self, run: dict, step: dict, outcome: str, target: str | None = "@next") -> None:
        if target in (None, "@next"):
            run["current"] = self.next_in_order(run, step["id"])
        elif target == "@end":
            run["current"] = None
        elif target in ("@fail", "@skip", "@cancel"):
            run["current"] = None
            run["status"] = {"@fail": "failed", "@skip": "skipped", "@cancel": "cancelled"}[target]
        else:
            run["current"] = target
        self.save(run)

    async def _ask(self, run: dict, step: dict, sr: dict, outcome: str) -> str | None:
        """Pause after a failed or questioning step. None → rerun the same step."""
        is_agent = step["type"] == "agent"
        output = (sr.get("output") or "").strip()
        title = {"question": f"Агент спрашивает: {step['title']}", "error": f"Ошибка: {step['title']}",
                 "conflict": f"Конфликт: {step['title']}", "timeout": f"Время вышло: {step['title']}"}.get(
            outcome, f"{step['title']}: {outcome}")
        actions = ["answer", "retry", "skip"] if is_agent else ["retry", "skip"]
        run["asking"] = {"key": sr["key"], "outcome": outcome}
        action, text = await self.wait_user(run, {"kind": "ask", "step": step["id"], "title": title,
                                                  "text": output[-12000:] or "Шаг завершился без вывода.",
                                                  "sid": sr.get("sid"), "actions": actions})
        run.pop("asking", None)
        if action == "answer":
            run["feedback"] = text
            run["pending"] = {"step": step["id"], "text": text, "kind": "answer"}
            self.event(run, "Ответ пользователя передан агенту")
            return None
        if action == "retry":
            self.event(run, "Шаг повторяется по решению пользователя")
            return None
        self.event(run, f"Шаг «{step['title']}» пропущен пользователем", "warn")
        sr.update(outcome="skipped")
        return self.next_in_order(run, step["id"]) or "@end"

    async def _finish(self, run: dict, status: str) -> None:
        if run.get("_finishing"):
            return
        run["_finishing"] = True
        try:
            run["wait"], run["attention"] = None, False
            await self.stands.stop(run["id"])
            run["stand"] = None
            await self._close_sessions(run)
            await self._cleanup_workspace(run, status)
            if run.get("issue") and run["trigger"].get("kind") == "linear_issues":
                await self._remember_issue(run)
            self.event(run, {"done": "Прогон завершён", "failed": "Прогон завершился ошибкой",
                             "cancelled": "Прогон отменён", "skipped": "Прогон пропущен"}.get(status, status),
                       "error" if status == "failed" else "info")
        finally:
            # The final status appears only after cleanup: «done» means the worktree is already gone.
            run["status"] = status
            run["current"] = None
            run["ended"] = run.get("ended") or time.time()
            run.pop("_finishing", None)
            self.save(run)
            self._schedule()

    async def _close_sessions(self, run: dict) -> None:
        """Closes idle CLI processes of the run's steps: on Windows their working folder cannot be removed otherwise."""
        tasks = []
        for sid in set(run.get("sessions", {}).values()):
            worker = self.mgr.workers.get(sid)
            task = getattr(worker, "task", None)
            if worker is not None and task is not None and not task.done():
                if getattr(worker, "busy", False):
                    try:
                        await self.mgr.stop(sid)
                    except Exception:
                        log.exception("Остановка сессии %s", sid)
                task.cancel()
                tasks.append(task)
        if tasks:
            await asyncio.wait(tasks, timeout=15)

    async def _cleanup_workspace(self, run: dict, status: str | None = None) -> None:
        project = run["snapshot"]["project"]
        base = run.get("base_workspace")
        if base and os.path.isdir(base) and (status or run["status"]) in TERMINAL:
            try:
                await asyncio.to_thread(gitflow.remove_worktree, project["cwd"], base, [])
                run["base_workspace"] = None
            except Exception as exc:
                self.event(run, f"Не удалось убрать копию для чтения {base}: {exc}", "warn")
        work = run.get("workspace")
        if not work or not os.path.isdir(work):
            return
        from .steps import copy_untracked
        try:
            tracked = [line for line in (await asyncio.to_thread(
                gitflow.git, work, "status", "--porcelain", "--untracked-files=no")).splitlines() if line.strip()]
            if tracked and (status or run["status"]) != "done":
                self.event(run, f"Рабочая копия оставлена: в ней есть незакоммиченные правки ({len(tracked)}) — {work}", "warn")
                return
            dest = self.root / "artifacts" / run["id"]
            skip = [*project["workspace"]["link_dirs"], *project["workspace"]["copy_files"]]
            saved = await asyncio.to_thread(copy_untracked, work, dest, skip)
            if saved:
                run["artifacts"] = {"path": str(dest), "files": saved[:200]}
                self.event(run, f"Сохранены неотслеживаемые файлы ({len(saved)}), например отчёты ревью: {dest}")
            await asyncio.to_thread(gitflow.remove_worktree, project["cwd"], work, project["workspace"]["link_dirs"])
            run["workspace"] = None
            self.event(run, "Рабочая копия удалена, ветка сохранена")
        except Exception as exc:
            self.event(run, f"Не удалось убрать рабочую копию {work}: {exc}", "warn")

    async def _remember_issue(self, run: dict) -> None:
        state = None
        try:
            state = (await asyncio.to_thread(linear.issue, run["issue"]["id"], 1))["state"]
        except linear.LinearError:
            state = (run.get("issue") or {}).get("state")
        memory = self.poll_state.setdefault(run["scenario"], {}).setdefault("issues", {})
        memory[run["issue"]["id"]] = {"run": run["id"], "state_end": state, "identifier": run["issue"].get("identifier")}
        self._save_poll()

    # --- agent sessions --------------------------------------------------------------------------------

    def _register_session(self, run: dict, sid: str, access: str) -> None:
        project = run["snapshot"]["project"]
        deny = ["Bash(git push:*)", "Bash(git push)", "Bash(gh:*)", "Bash(gh)", "Bash(git remote set-url:*)",
                "Bash(git remote add:*)", "AskUserQuestion", *(f"mcp__linear__{t}" for t in LINEAR_WRITE_TOOLS)]
        permissions: dict = {"deny": deny}
        if access == "read":
            # Read-only steps run in dontAsk mode: anything outside this allow list is refused without a prompt.
            permissions["deny"] = [*deny, "Edit", "Write", "NotebookEdit", "MultiEdit"]
            permissions["allow"] = list(READ_ONLY_ALLOW)
        settings = {"permissions": permissions, "enableAllProjectMcpServers": True}
        env = {**project["workspace"].get("env", {}), **gitflow.agent_git_env(project["remote"]), "OMNEX_SCENARIO_RUN": run["id"]}
        self.mgr.session_overrides[sid] = {"settings": json.dumps(settings, ensure_ascii=False), "env": env}
        run.setdefault("session_access", {})[sid] = access

    # --- Linear triggers ---------------------------------------------------------------------------------

    async def _poll_triggers(self) -> None:
        now = time.time()
        for scenario in list(self.items):
            trigger = scenario.get("trigger")
            if not scenario.get("enabled") or not trigger or scenario["id"] in self.polling:
                continue
            state = self.poll_state.setdefault(scenario["id"], {})
            if state.get("last_poll") and now - state["last_poll"] < trigger["interval"] * 60:
                continue
            if not linear.in_hours(trigger.get("hours"), now):
                continue
            self.polling.add(scenario["id"])
            try:
                if trigger["kind"] == "linear_issues":
                    await self._poll_issues(scenario, state)
                else:
                    await self._poll_comments(scenario, state)
                state["error"] = None
            except (linear.LinearError, model.Invalid) as exc:
                state["error"] = str(exc)
            except Exception as exc:
                log.exception("Опрос Linear для сценария %s", scenario["id"])
                state["error"] = f"Ошибка опроса: {exc}"
            finally:
                state["last_poll"] = time.time()
                self.polling.discard(scenario["id"])
                self._save_poll()
                self._publish({"type": "scenarios_changed"})

    async def _poll_issues(self, scenario: dict, state: dict) -> None:
        trigger = scenario["trigger"]
        found = await asyncio.to_thread(linear.find_issues, trigger["team"], trigger["states"], trigger["labels"], trigger["assignee"])
        memory = state.setdefault("issues", {})
        for item in sorted(found, key=lambda i: i.get("updated_at") or ""):
            if self.active_for_issue(scenario["id"], item["id"]):
                continue
            seen = memory.get(item["id"])
            if seen:
                if seen.get("state_end") is None and seen.get("run") in self.runs:
                    continue  # the last run has not recorded its outcome yet
                if seen.get("state_end") is not None and seen["state_end"].casefold() == item["state"].casefold():
                    continue  # still in the state the last run left it in — not a new event
            queued = sum(1 for r in self.runs.values() if r["scenario"] == scenario["id"] and r["status"] == "queued")
            if queued >= scenario["limits"]["max_queue"]:
                break
            try:
                full = await asyncio.to_thread(linear.issue, item["id"])
                await self.start(scenario["id"], issue_data=full, trigger={"kind": "linear_issues", "state": item["state"]})
            except model.Invalid as exc:
                state["error"] = str(exc)

    async def _poll_comments(self, scenario: dict, state: dict) -> None:
        trigger = scenario["trigger"]
        since = state.get("since") or linear.iso_now()
        state["since"] = since
        self.viewer = self.viewer or await asyncio.to_thread(linear.viewer)
        mention = "@" + (self.viewer.get("displayName") or "") if self.viewer.get("displayName") else ""
        comments = await asyncio.to_thread(linear.new_comments, trigger["team"], since, self.viewer["id"], mention)
        seen = state.setdefault("seen_comments", [])
        newest = since
        for item in comments:
            if item["id"] in seen:
                newest = max(newest, item["at"] or newest)
                continue
            issue_ref = (item.get("issue") or {}).get("id")
            if not issue_ref:
                continue
            if self.active_for_issue(scenario["id"], issue_ref):
                break  # answer one thread at a time; the next poll picks it up
            full = await asyncio.to_thread(linear.issue, issue_ref)
            comment = {k: item[k] for k in ("id", "body", "author", "url", "at", "parent_id")}
            await self.start(scenario["id"], issue_data=full, trigger={"kind": "linear_comments", "comment": comment})
            seen.append(item["id"])
            del seen[:-500]
            newest = max(newest, item["at"] or newest)
        state["since"] = newest


READ_ONLY_ALLOW = (
    "Read", "Glob", "Grep", "LS", "TodoWrite", "Task", "Agent", "WebFetch", "WebSearch",
    *(f"Bash(git {cmd}:*)" for cmd in ("log", "diff", "show", "status", "branch", "rev-parse", "ls-files", "blame",
                                       "merge-base", "describe", "shortlog", "cat-file", "ls-tree", "grep", "for-each-ref")),
    *(f"mcp__linear__{t}" for t in ("get_issue", "list_comments", "list_issues", "get_document", "list_documents",
                                     "get_project", "list_projects", "get_team", "get_user", "list_issue_statuses",
                                     "list_issue_labels", "search_documentation", "get_attachment", "extract_images")),
)

LINEAR_WRITE_TOOLS = (
    "create_attachment", "create_attachment_from_upload", "create_initiative_label", "create_issue_label",
    "delete_attachment", "delete_comment", "delete_home_resource", "delete_status_update", "mark_notification",
    "prepare_attachment_upload", "prepare_file_upload", "restore_initiative_label", "restore_issue_label",
    "restore_project_label", "retire_initiative_label", "retire_issue_label", "retire_project_label", "save_comment",
    "save_document", "save_home_pin", "save_home_section", "save_initiative", "save_initiative_label", "save_issue",
    "save_issue_label", "save_milestone", "save_project", "save_project_label", "save_release", "save_release_note",
    "save_status_update", "share_document", "share_issue", "unshare_document", "unshare_issue",
)
