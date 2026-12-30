from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial

from fastapi import FastAPI

from app import (
    agent_defs,
    auth,
)
from app.accounts import SYSTEM_DIR
from app.browser import Browser
from app.config import ENV_PATH, Config, load_config
from app.container import Container
from app.projects_migrate import log_summary, needs_migration
from app.projects_migrate import migrate as migrate_projects
from app.repositories.mcp import McpRepository
from app.repositories.preferences import PreferenceRepository
from app.runner import Manager
from app.scenarios.engine import Scenarios
from app.services import addons, argus, theme_assets
from app.services.chat_sync import ChatSync
from app.services.cli_updates import CliUpdates
from app.services.job_results import report_job_result
from app.services.mcp import McpService
from app.services.model_catalog import refresh_models
from app.services.preferences import PreferenceService
from app.services.session_queries import SessionQueryService
from app.services.storage import Storage
from app.services.updater import Updater
from app.terminal import TerminalAccess
from app.webapp_tasks import WebAppTasks

log = logging.getLogger(__name__)


def build_container(cfg: Config) -> Container:
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    # Однократный переход: папки чатов → проекты, простые чаты → data/chats. Ничего не удаляет.
    if needs_migration(cfg):
        try:
            log_summary(migrate_projects(cfg))
        except Exception:
            log.exception("Не удалось перенести данные к проектам — работаем на старых данных")
    mgr = Manager(cfg, ENV_PATH)
    preferences = PreferenceService(PreferenceRepository(cfg.data_dir), mgr.publish_all)
    addons.configure(cfg.data_dir)
    argus.configure(cfg.data_dir)
    theme_assets.configure(cfg.data_dir)
    mcp = McpService(McpRepository(SYSTEM_DIR["codex"], partial(mgr.accounts.sync_files, "codex")))
    browser = Browser(cfg)
    mgr.browser = browser
    browser.agent_busy = lambda sid: bool(
        (worker := mgr.workers.get(sid)) and (worker.busy or not worker.queue.empty())
    )
    # Claude and Codex of one shared chat use the chat's window; other sessions and job runs get their own.
    browser.lane_of = lambda sid: chat.sid if (chat := mgr.conversations.owners.get(sid)) else sid
    browser.on_wait_change = lambda: mgr.publish_all({"type": "jobs_changed"})
    # Задания по расписанию выполняет сам сервер WebApp: Claude — через Claude Code CLI, Codex — через Codex CLI.
    jobs = {engine: WebAppTasks(cfg, mgr, engine) for engine in ("claude", "codex", "api")}
    # Сценарии: конвейеры агентов (Linear → ветка → review-loop → «ОК» → публикация), см. SCENARIOS.md.
    scenarios = Scenarios(cfg, mgr)
    mgr.limit_waits.skip = lambda sid: (
        any(t.owns(sid) for t in jobs.values()) or scenarios.session_link(sid) is not None
    )
    limiter = auth.LoginLimiter()
    totp = auth.TotpVerifier(cfg.totp_secret) if cfg.totp_secret else None
    terminal = TerminalAccess()
    agent_defs.codex_homes = lambda: [
        a.home
        for a in list(mgr.accounts.items.values())
        if a.engine == "codex" and a.kind == "managed" and a.id not in mgr.accounts.deleting
    ]
    agent_defs.sync_config = lambda: mgr.accounts.sync_files("codex")
    updater = Updater(
        mgr.publish_all,
        lambda: bool(mgr.running() or mgr.background()),
        cli=CliUpdates(mgr, partial(refresh_models, cfg, mgr)),
    )
    storage = Storage(mgr, cfg.data_dir)
    # Синхронизация списка чатов по HTTP: версии и дельты поверх реальных строк SessionQueryService.
    chat_sync = ChatSync(SessionQueryService(cfg, mgr, jobs, scenarios).list_sessions)

    browser.report_result = partial(report_job_result, jobs)
    (cfg.data_dir / "uploads").mkdir(parents=True, exist_ok=True)
    return Container(
        cfg,
        mgr,
        browser,
        jobs,
        scenarios,
        limiter,
        totp,
        terminal,
        updater,
        storage,
        preferences,
        mcp,
        chat_sync,
    )


def initialize(app: FastAPI) -> Container:
    """Prepare an application once, including for servers mounted without lifespan."""
    if not hasattr(app.state, "container"):
        app.state.container = build_container(load_config())
    return app.state.container


@asynccontextmanager
async def lifespan(app: FastAPI):
    state = initialize(app)
    mgr = state.mgr
    async with AsyncExitStack() as stack:
        stack.push_async_callback(state.browser.close)
        stack.push_async_callback(mgr.shutdown)
        await asyncio.to_thread(mgr.processes.reap)
        await mgr.start_accounts()
        tasks = [asyncio.create_task(mgr.resume_interrupted())]
        try:
            mgr.limit_waits.start()
            for scheduler in state.jobs.values():
                stack.push_async_callback(scheduler.shutdown)
                scheduler.start()
            stack.push_async_callback(state.scenarios.shutdown)
            state.scenarios.start_loop()
            tasks.append(asyncio.create_task(refresh_models(state.cfg, mgr)))
            tasks.append(asyncio.create_task(state.updater.loop()))
            tasks.append(asyncio.create_task(asyncio.to_thread(argus.autostart)))
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
