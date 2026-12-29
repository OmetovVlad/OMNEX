"""Project-scoped delegation from a WebApp turn to a separate CLI session."""

from __future__ import annotations

import asyncio
from contextlib import aclosing, suppress
from dataclasses import dataclass
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import time
import tomllib
from typing import Literal
import uuid

import claude_agent_sdk as sdk
from pydantic import BaseModel, Field

from .accounts import Account, NO_WINDOW, cli_binary, kill_process
from .infrastructure.json_storage import read_json, save_json
from .agents import clip
from .codex import _tool_item, mcp_cli_args
from .config import norm_path
from .projects import extra_folders
from .delegation_files_mcp import READ as WORKSPACE_READ, WRITE as WORKSPACE_WRITE
from .delegation_worktree import Worktree
from .history import result_text

log = logging.getLogger(__name__)
TIMEOUT = 240
SERVER = "webapp_delegation"
READ_TOOLS = ["Read", "Glob", "Grep"]


class WorkerProfile(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"^\S(?:[^\r\n]*\S)?$")
    account: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
    access: Literal["read_only", "worktree"] = "read_only"


class Team(BaseModel):
    workers: list[WorkerProfile] = Field(default_factory=list, max_length=8)


class Call(BaseModel):
    sid: str = Field(min_length=1, max_length=200)
    action: Literal["list_workers", "delegate"]
    worker: str | None = Field(default=None, max_length=60)
    task: str | None = Field(default=None, max_length=8000)
    title: str | None = Field(default=None, max_length=120)
    edit: bool = False


@dataclass
class Run:
    sid: str
    id: str
    profile: WorkerProfile
    account: Account
    cwd: str
    task: str
    edit: bool = False
    job: asyncio.Task | None = None
    stopped: bool = False
    usage: dict | None = None
    model: str | None = None


class Delegation:
    def __init__(self, mgr):
        self.mgr = mgr
        self.path = mgr.cfg.data_dir / "delegation.json"
        self.teams = read_json(self.path, {}) or {}
        self.secret = secrets.token_bytes(32)
        self.turns: dict[str, Run] = {}
        self.jobs: dict[asyncio.Task, Run] = {}
        self.interrupted: set[str] = set()
        self.closed = False

    def _cwd(self, cwd: str) -> str:
        """Проверенная рабочая папка чата (абсолютный нормированный путь)."""
        if not Path(cwd).is_absolute():
            raise ValueError("Выберите доступную папку проекта")
        path = norm_path(cwd)
        if not self.mgr.cfg.path_allowed(path) or not Path(path).is_dir():
            raise ValueError("Выберите доступную папку проекта")
        return path

    def _project(self, cwd: str) -> str:
        """Ключ команды исполнителей: проект целиком, а для папки вне проекта — сама папка."""
        path = self._cwd(cwd)
        projects = getattr(self.mgr, "projects", None)
        project = projects.find_by_folder(path) if projects is not None else None
        return f"project:{project['id']}" if project else path

    def _folders(self, cwd: str) -> list[str]:
        """Все папки проекта чата (пусто для папки вне проекта)."""
        projects = getattr(self.mgr, "projects", None)
        project = projects.find_by_folder(self._cwd(cwd)) if projects is not None else None
        return [folder["path"] for folder in project["folders"]] if project else []

    def team(self, cwd: str) -> Team:
        key = self._project(cwd)
        workers = self.teams.get(key)
        if workers is None and key != norm_path(cwd):
            # команда, сохранённая до появления проектов, лежала под ключом папки
            workers = self.teams.get(norm_path(cwd))
        return Team(workers=workers or [])

    def save(self, cwd: str, team: Team) -> Team:
        path = self._project(cwd)
        names = {p.name.casefold() for p in team.workers}
        if len(names) != len(team.workers):
            raise ValueError("У каждого исполнителя должно быть своё имя")
        for profile in team.workers:
            if profile.model.casefold() == "default":
                raise ValueError("Укажите модель исполнителя")
            if self.mgr.accounts.require(profile.account).engine not in ("claude", "codex"):
                raise ValueError("Выберите аккаунт Claude или Codex")
        teams = {**self.teams, path: team.model_dump()["workers"]}
        if not team.workers:
            teams.pop(path, None)
        # старые копии под ключами папок проекта больше не нужны
        for folder in [cwd, *self._folders(cwd)]:
            key = norm_path(folder)
            if key != path:
                teams.pop(key, None)
        save_json(self.path, teams)
        self.teams = teams
        return team

    def token(self, sid: str) -> str:
        return hmac.new(self.secret, sid.encode("utf-8"), hashlib.sha256).hexdigest()

    @property
    def artifacts(self) -> Path:
        return self.mgr.cfg.data_dir.resolve() / "delegation-artifacts"

    def is_artifact(self, path: Path) -> bool:
        return path.parent == self.artifacts and bool(re.fullmatch(r"delegation-[0-9a-f]{32}\.patch", path.name))

    def mcp_config(self, sid: str) -> dict:
        return {"type": "stdio", "command": sys.executable,
                "args": [str(Path(__file__).with_name("delegation_mcp.py"))],
                "env": {"WEBAPP_DELEGATION_URL": f"http://127.0.0.1:{getattr(self.mgr.cfg, 'port', 8787)}/api/delegation/agent",
                        "WEBAPP_DELEGATION_TOKEN": self.token(sid), "WEBAPP_DELEGATION_SID": sid}}

    async def call(self, body: Call) -> dict:
        parent = self.mgr.workers.get(body.sid)
        if self.closed or parent is None or not parent.busy or parent.closing or body.sid in self.interrupted:
            raise ValueError("Делегировать можно во время активного хода")
        team = self.team(parent.cwd)
        if body.action == "list_workers":
            workers = []
            for profile in team.workers:
                try:
                    account = self.mgr.accounts.require(profile.account)
                    self.mgr.accounts.require_ready(account.id, account.engine)
                except ValueError:
                    continue
                workers.append({"name": profile.name, "engine": account.engine, "account": account.name,
                                "model": profile.model, "access": profile.access})
            return {"workers": workers}

        task = (body.task or "").strip()
        if not task:
            raise ValueError("Опишите поручение исполнителю")
        worker_name = (body.worker or "").casefold()
        prior = self.turns.get(body.sid)
        if prior is not None:
            if prior.profile.name.casefold() == worker_name and prior.task == task and prior.edit == body.edit:
                return await asyncio.shield(prior.job)
            raise ValueError("В этом ходе уже назначен исполнитель")
        profile = next((p for p in team.workers if p.name.casefold() == worker_name), None)
        if profile is None:
            raise ValueError("Выберите исполнителя из списка list_workers")
        if body.edit and (profile.access != "worktree" or self.mgr.prefs.get(body.sid)["mode"] == "plan"):
            raise ValueError("Для правок нужен исполнитель с доступом к worktree и ход с разрешением на редактирование")
        account = self.mgr.accounts.require(profile.account)
        self.mgr.accounts.require_ready(account.id, account.engine)
        run = Run(body.sid, f"delegation-{uuid.uuid4().hex}", profile, account, self._cwd(parent.cwd), task, edit=body.edit)
        title = (body.title or "").strip() or task.splitlines()[0][:120]
        self.mgr.agents.upsert(run.sid, run.id, source="delegation", engine=account.engine,
                               name=profile.name, account_name=account.name, model=profile.model, prompt=task,
                               description=title, can_stop=True)
        run.job = asyncio.create_task(self._run(run), name=run.id)
        self.turns[body.sid] = run
        self.jobs[run.job] = run
        run.job.add_done_callback(self.jobs.pop)
        return await asyncio.shield(run.job)

    def end_turn(self, sid: str) -> None:
        self.interrupted.discard(sid)
        run = self.turns.pop(sid, None)
        if run:
            self._cancel(run)

    def interrupt(self, sid: str) -> None:
        self.interrupted.add(sid)
        if run := self.turns.get(sid):
            self._cancel(run)

    async def stop(self, sid: str, node: dict) -> None:
        run = self.turns.get(sid)
        if run is None or run.id != node["id"] or not self._cancel(run):
            raise ValueError("Исполнитель уже завершён")
        await asyncio.shield(run.job)

    @staticmethod
    def _cancel(run: Run) -> bool:
        if run.job is None or run.job.done() or run.stopped:
            return False
        run.stopped = True
        # A coroutine cancelled before its first instruction cannot finalize its node.
        asyncio.get_running_loop().call_soon(run.job.cancel)
        return True

    def account_in_use(self, account_id: str) -> bool:
        return any(run.account.id == account_id for run in self.jobs.values())

    async def close(self) -> None:
        self.closed = True
        for sid in list(self.turns):
            self.end_turn(sid)
        await asyncio.gather(*self.jobs, return_exceptions=True)

    async def _run(self, run: Run) -> dict:
        started = time.monotonic()
        worktree, patch = None, b""
        try:
            async with asyncio.timeout(TIMEOUT):
                await self._in_thread(self.mgr.accounts.prepare, run.account)
                if run.edit:
                    path = self.mgr.cfg.data_dir.resolve() / "delegation-worktrees" / run.id
                    worktree = Worktree(run.cwd, path, self.mgr.cfg.path_allowed)
                    run.cwd = await self._in_thread(worktree.create)
                summary = await (self._claude(run) if run.account.engine == "claude" else self._codex(run))
                if worktree:
                    patch = await self._in_thread(worktree.diff)
            status = "completed"
        except asyncio.CancelledError:
            status, summary = "stopped", "Делегирование остановлено"
        except TimeoutError:
            status, summary = "failed", "Истекло время выполнения поручения"
        except (ValueError, RuntimeError) as exc:
            status, summary = "failed", clip(exc, 2000)
        except Exception:
            log.exception("Ошибка делегирования %s", run.id)
            status, summary = "failed", "Не удалось запустить исполнителя. Проверьте вход и модель аккаунта."

        artifact = {}
        if worktree:
            try:
                if patch and not run.stopped:
                    directory = self.artifacts
                    directory.mkdir(parents=True, exist_ok=True)
                    if directory.resolve() != directory:
                        raise OSError("Папка патчей перенаправлена")
                    output = directory / f"{run.id}.patch"
                    output.write_bytes(patch)
                    artifact = {"patch_path": str(output.resolve()), "diff": clip(patch.decode("utf-8", "replace"), 5000)}
                    summary += f"\n\nПатч: {artifact['patch_path']}"
                elif status == "completed":
                    summary += "\n\nИзменений в рабочей копии нет."
            except OSError:
                log.exception("Не удалось записать патч %s", run.id)
                status, summary = "failed", "Исполнитель закончил, но сохранить патч не удалось"
            try:
                await self._in_thread(worktree.close)
            except asyncio.CancelledError:
                status = "stopped"
            except (ValueError, OSError):
                log.exception("Не удалось убрать worktree %s", run.id)
                summary += f"\n\nРабочая копия осталась в {worktree.path}"

        if run.stopped:
            status, summary = "stopped", "Делегирование остановлено"

        if run.account.engine == "codex":
            self.mgr.codex_limits.invalidate(run.account.id)
            self.mgr.publish_all({"type": "limits", "engine": "codex", "id": run.account.id})
        usage = {**(run.usage or {}), "duration_ms": round(1000 * (time.monotonic() - started))}
        feed = self.mgr.agents.items.get((run.sid, run.id), [])[-40:]
        model = run.model or run.profile.model
        self.mgr.agents.upsert(run.sid, run.id, status=status, summary=summary, usage=usage, model=model, feed=feed,
                               patch_path=artifact.get("patch_path"))
        self.mgr.agents.flush()
        return {"id": run.id, "status": status, "worker": run.profile.name, "engine": run.account.engine,
                "account": run.account.name, "model": model, "summary": clip(summary, 8000), **artifact}

    @staticmethod
    async def _in_thread(operation, *args):
        # A blocking operation can finish after cancellation. Wait before releasing its resources.
        task = asyncio.create_task(asyncio.to_thread(operation, *args))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.gather(task, return_exceptions=True)
            raise

    def _item(self, run: Run, item: dict) -> None:
        if item.get("text"):
            item["text"] = clip(item["text"], 4000)
        if item.get("result"):
            item["result"]["text"] = clip(item["result"].get("text"), 3000)
        self.mgr.agents.add_item(run.sid, run.id, item)
        self.mgr.agents.upsert(run.sid, run.id, action="Читает проект" if item["kind"] == "tool" else "Готовит ответ",
                               detail=item.get("name", ""), zone="desk")

    @staticmethod
    def _prompt(run: Run) -> str:
        access = ("Внеси изменения в текущей рабочей копии. Опиши правки и выполненные проверки. " if run.edit
                  else "Выполни поручение в режиме чтения. Верни результат с путями и строками, если применимо. ")
        if run.account.engine == "codex":
            access += "Для работы с файлами сначала используй инструменты MCP webapp_workspace с относительными путями. "
        if run.edit:
            access += "Бэкенд сформирует патч по рабочей копии после твоего ответа. "
        return access + "Укажи, что осталось непроверенным.\n\n" + run.task

    async def _claude(self, run: Run) -> str:
        tools = [*READ_TOOLS, "Edit", "Write"] if run.edit else READ_TOOLS

        async def constrain_edit(event, _tool_use_id, _context):
            cwd = Path(run.cwd).resolve()
            file = (event.get("tool_input") or {}).get("file_path")
            if isinstance(file, str) and file:
                target = Path(os.path.abspath(cwd / file))
                resolved = target.resolve()
                if (target.is_relative_to(cwd) and resolved.is_relative_to(cwd)
                        and all(p.casefold() != ".git" for p in target.relative_to(cwd).parts)
                        and all(p.casefold() != ".git" for p in resolved.relative_to(cwd).parts)):
                    return {}
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": "Правки разрешены внутри рабочей копии без метаданных Git"}}

        # остальные папки проекта доступны на чтение и в режиме правки (правки ограничены run.cwd)
        add_dirs = extra_folders(self._folders(run.cwd), run.cwd)
        options = sdk.ClaudeAgentOptions(
            cwd=run.cwd, cli_path=cli_binary("claude", self.mgr.cfg.cli_path), model=run.profile.model,
            env=run.account.sdk_env(), tools=tools, allowed_tools=tools,
            permission_mode="dontAsk", strict_mcp_config=True, setting_sources=[], max_turns=12,
            extra_args={"restricted": None, "no-session-persistence": None},
            **({"add_dirs": add_dirs} if add_dirs else {}),
            hooks={"PreToolUse": [sdk.HookMatcher(matcher="Edit|Write", hooks=[constrain_edit], on_failure="block")]} if run.edit else None,
        )
        summary = ""
        async with aclosing(sdk.query(prompt=self._prompt(run), options=options)) as messages:
            async for message in messages:
                if isinstance(message, sdk.AssistantMessage):
                    run.model = message.model or run.model
                    for block in message.content:
                        if isinstance(block, sdk.TextBlock) and block.text.strip():
                            summary = block.text
                            self._item(run, {"id": uuid.uuid4().hex, "kind": "text", "text": block.text})
                        elif isinstance(block, sdk.ToolUseBlock):
                            self._item(run, {"id": block.id, "kind": "tool", "name": block.name,
                                             "input": block.input, "result": None})
                elif isinstance(message, sdk.UserMessage) and isinstance(message.content, list):
                    for block in message.content:
                        if isinstance(block, sdk.ToolResultBlock):
                            result = {"text": clip(result_text(block.content), 3000), "is_error": bool(block.is_error)}
                            self.mgr.agents.patch_item(run.sid, run.id, block.tool_use_id, result=result)
                elif isinstance(message, sdk.ResultMessage):
                    raw = message.usage or {}
                    run.usage = {"total_tokens": sum(raw.get(k) or 0 for k in (
                        "input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))}
                    if message.is_error or message.subtype != "success":
                        raise RuntimeError(message.result or " ".join(message.errors or []) or message.subtype)
                    return message.result or summary or "Исполнитель завершился без текста."
        raise RuntimeError("Claude завершился без результата")

    @staticmethod
    def _codex_permissions(run: Run) -> list[str]:
        if os.name == "nt":
            try:
                config = tomllib.loads((run.account.home / "config.toml").read_text("utf-8"))
                windows = (config.get("windows") or {}).get("sandbox")
            except (OSError, ValueError):
                windows = None
            mode = "workspace-write" if run.edit else "read-only"
            args = ["--sandbox", mode, "-c", "sandbox_workspace_write.network_access=false"]
            if windows in ("elevated", "unelevated"):
                args += ["-c", f'windows.sandbox="{windows}"']
            return args
        access = "write" if run.edit else "read"
        return ["-c", 'default_permissions="webapp-delegate"',
                 "-c", f'permissions.webapp-delegate.filesystem={{":minimal"="read", ":workspace_roots"={{"."="{access}"}}}}',
                 "-c", 'permissions.webapp-delegate.network.enabled=false']

    @staticmethod
    async def _stderr(stream: asyncio.StreamReader) -> str:
        tail = b""
        while chunk := await stream.read(4096):
            tail = (tail + chunk)[-4096:]
        return tail.decode("utf-8", "replace").strip()

    async def _codex(self, run: Run) -> str:
        file_tools = WORKSPACE_READ + WORKSPACE_WRITE if run.edit else WORKSPACE_READ
        file_args = mcp_cli_args("webapp_workspace", {
            "command": sys.executable,
            "args": [str(Path(__file__).with_name("delegation_files_mcp.py"))],
            "env": {"WEBAPP_WORKER_ROOT": run.cwd, "WEBAPP_WORKER_EDIT": "1" if run.edit else "0"},
        }, file_tools, 30)
        args = run.account.command("exec", "--json", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                                   "-C", run.cwd, "-m", run.profile.model, *self._codex_permissions(run),
                                   "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
                                   "-c", 'shell_environment_policy.inherit="core"',
                                   "-c", "mcp_servers={}", *file_args, "-c", "projects={}", "--disable", "apps", "--disable", "hooks",
                                   "--enable", "shell_tool", "--disable", "multi_agent", "--disable", "multi_agent_v2", "-")
        process = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=run.account.process_env(),
            creationflags=NO_WINDOW, start_new_session=os.name != "nt", limit=8 * 1024 * 1024)
        stderr = asyncio.create_task(self._stderr(process.stderr))
        summary, error, completed = "", "", False
        try:
            process.stdin.write(self._prompt(run).encode("utf-8"))
            await process.stdin.drain()
            process.stdin.close()
            async for line in process.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                kind = event.get("type", "")
                if kind.startswith("item."):
                    item = event.get("item") or {}
                    if item.get("type") == "agent_message" and kind == "item.completed":
                        summary = item.get("text") or summary
                        self._item(run, {"id": item["id"], "kind": "text", "text": summary})
                    elif tool := _tool_item(item):
                        self._item(run, {**tool, "id": item["id"]})
                elif kind == "turn.completed":
                    completed = True
                    raw = event.get("usage") or {}
                    run.usage = {"total_tokens": (raw.get("input_tokens") or 0) + (raw.get("output_tokens") or 0)}
                elif kind in ("error", "turn.failed"):
                    error = (event.get("error") or {}).get("message") or event.get("message") or error
            code = await process.wait()
            if code or not completed:
                detail = await stderr
                raise RuntimeError(error or "\n".join(detail.splitlines()[-2:]) or f"Codex завершился без результата (код {code})")
            return summary or "Исполнитель завершился без текста."
        finally:
            if process.returncode is None:
                if os.name == "nt":
                    with suppress(OSError, subprocess.SubprocessError):
                        await asyncio.to_thread(kill_process, process.pid)
                else:
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                if process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.kill()
                # Drain the pipe after kill, including when a line exceeded the reader limit.
                await process.stdout.read()
                await process.wait()
            await asyncio.gather(stderr, return_exceptions=True)
