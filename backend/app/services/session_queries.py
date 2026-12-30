from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass

import claude_agent_sdk as sdk

from app import sessinfo
from app.core.config import Config
from app.core.exceptions import AccessDenied
from app.runner import Manager
from app.scenarios.engine import Scenarios
from app.webapp_tasks import WebAppTasks


def _session_dict(s: sdk.SDKSessionInfo, running: set[str], accounts: dict) -> dict:
    return {
        "id": s.session_id,
        "title": s.custom_title or s.summary or s.first_prompt or "Без названия",
        "cwd": s.cwd,
        "updated": s.last_modified,
        "created": s.created_at,
        "branch": s.git_branch,
        "running": s.session_id in running,
        "accounts": accounts,
        "profile": accounts["claude"],
        "engine": "claude",
    }


def _listed_workspace(cfg: Config, cwd: str | None) -> bool:
    return cfg.path_allowed(cwd) and not sessinfo.is_internal_workspace(cwd, cfg.data_dir)


def _job_links(jobs: dict[str, WebAppTasks], codex_sessions: list[dict]) -> dict[str, dict]:
    return {
        **jobs["claude"].run_links(),
        **jobs["codex"].run_links(codex_sessions),
        **jobs["api"].run_links(),
    }


@dataclass(frozen=True)
class SessionQueryService:
    cfg: Config
    mgr: Manager
    jobs: dict[str, WebAppTasks]
    scenarios: Scenarios

    async def list_sessions(self, cwd: str | None, limit: int | None, project_id: str | None) -> list[dict]:
        """Сессии всех движков. projectId=null — только чаты без проекта."""
        cfg, mgr = self.cfg, self.mgr
        if cwd is not None and not cfg.path_allowed(cwd):
            raise AccessDenied("Папка не разрешена")
        items = await asyncio.to_thread(sessinfo.list_sessions, cwd, None)
        items = [s for s in items if _listed_workspace(cfg, s.cwd) and not mgr.team.is_worker(s.session_id)]
        await asyncio.to_thread(mgr.accounts.scan_desktop)
        running = mgr.running()
        out = [_session_dict(s, running, mgr.account_ids(s.session_id)) for s in items]
        codex_sessions = await asyncio.to_thread(mgr.codex.list)
        for c in codex_sessions:
            if (
                c["empty"]
                or mgr.team.is_worker(c["id"])
                or not _listed_workspace(cfg, c["cwd"])
                or (
                    cwd is not None
                    and os.path.normcase(os.path.normpath(c["cwd"]))
                    != os.path.normcase(os.path.normpath(cwd))
                )
            ):
                continue
            accounts = mgr.account_ids(c["id"])
            out.append(
                {
                    "id": c["id"],
                    "title": c["title"],
                    "cwd": c["cwd"],
                    "updated": c["updated"],
                    "created": c["created"],
                    "branch": None,
                    "running": c["id"] in running,
                    "accounts": accounts,
                    "profile": accounts["claude"],
                    "engine": "codex",
                }
            )
        out = [s for s in out if s["id"] not in mgr.conversations.owners]
        out.extend(
            s
            for s in mgr.conversations.session_list()
            if _listed_workspace(cfg, s["cwd"])
            and (
                cwd is None
                or os.path.normcase(os.path.normpath(s["cwd"])) == os.path.normcase(os.path.normpath(cwd))
            )
        )
        # Проект: из данных чата, а для нативных сессий — по папке.
        for s in out:
            if not s.get("projectId"):
                project = mgr.projects.find_by_folder(s.get("folder", s.get("cwd")))
                # Новый чат в папке скрытого проекта остаётся в «Чатах», иначе он пропал бы из панели.
                if project and project["hidden"] and s["id"] in mgr.conversations.chats:
                    project = None
                s["projectId"] = project["id"] if project else None
        if project_id is not None:
            wanted = None if project_id in ("null", "none", "") else project_id
            out = [s for s in out if (s.get("projectId") or None) == wanted]
        # Чаты запусков показываются внутри своего задания, а не в общем списке
        links = await asyncio.to_thread(_job_links, self.jobs, codex_sessions)
        scenario_links = self.scenarios.session_links()
        for s in out:
            s["job"] = links.get(s["id"])
            s["scenario"] = scenario_links.get(s["id"])
        out.sort(key=lambda s: s["updated"] or 0, reverse=True)
        out = out[:limit]
        background = mgr.background()  # ход кончился, но фоновые субагенты ещё работают
        for s in out:
            s["background"] = s["id"] in background
        children = {s["id"]: mgr.agents.session_children(s["id"]) for s in out}
        native_ids = {child for ids in children.values() for child in ids}
        threads = {c["id"]: c["thread"] for c in codex_sessions if c.get("thread")}
        parents = await mgr.agents.subagent_sessions(native_ids, threads)
        for s in out:
            s["has_subagents"] = any(child in parents for child in children[s["id"]])
        return out
