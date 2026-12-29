from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request
from starlette.requests import HTTPConnection

from app import auth
from app.browser import Browser
from app.container import Container
from app.core.config import Config
from app.repositories.project_links import ProjectLinks
from app.runner import Manager
from app.scenarios.engine import Scenarios
from app.services.accounts import AccountService
from app.services.authentication import AuthService
from app.services.files import FileService
from app.services.jobs import JobService
from app.services.limits import LimitService
from app.services.mcp import McpService
from app.services.preferences import PreferenceService
from app.services.project_sessions import ProjectSessionService
from app.services.projects import ProjectService
from app.services.session_queries import SessionQueryService
from app.services.sessions import SessionService
from app.services.skills import SkillService
from app.services.storage import Storage
from app.services.updater import Updater
from app.terminal import TerminalAccess
from app.webapp_tasks import WebAppTasks


async def get_container(connection: HTTPConnection) -> Container:
    return connection.app.state.container


ContainerDep = Annotated[Container, Depends(get_container)]


async def get_cfg(state: ContainerDep) -> Config:
    return state.cfg


ConfigDep = Annotated[Config, Depends(get_cfg)]


async def get_mgr(state: ContainerDep) -> Manager:
    return state.mgr


ManagerDep = Annotated[Manager, Depends(get_mgr)]


async def get_browser(state: ContainerDep) -> Browser:
    return state.browser


BrowserDep = Annotated[Browser, Depends(get_browser)]


async def get_jobs(state: ContainerDep) -> dict[str, WebAppTasks]:
    return state.jobs


JobsDep = Annotated[dict[str, WebAppTasks], Depends(get_jobs)]


async def get_scenarios(state: ContainerDep) -> Scenarios:
    return state.scenarios


ScenariosDep = Annotated[Scenarios, Depends(get_scenarios)]


async def get_limiter(state: ContainerDep) -> auth.LoginLimiter:
    return state.limiter


LimiterDep = Annotated[auth.LoginLimiter, Depends(get_limiter)]


async def get_totp(state: ContainerDep) -> auth.TotpVerifier | None:
    return state.totp


TotpDep = Annotated[auth.TotpVerifier | None, Depends(get_totp)]


async def get_terminal(state: ContainerDep) -> TerminalAccess:
    return state.terminal


TerminalDep = Annotated[TerminalAccess, Depends(get_terminal)]


async def get_updater(state: ContainerDep) -> Updater:
    return state.updater


UpdaterDep = Annotated[Updater, Depends(get_updater)]


async def get_storage(state: ContainerDep) -> Storage:
    return state.storage


StorageDep = Annotated[Storage, Depends(get_storage)]


async def get_project_service(mgr: ManagerDep) -> ProjectService:
    return mgr.projects.service


ProjectsDep = Annotated[ProjectService, Depends(get_project_service)]


async def get_project_sessions(mgr: ManagerDep, projects: ProjectsDep) -> ProjectSessionService:
    return ProjectSessionService(
        projects,
        mgr.conversations,
        ProjectLinks(mgr.cfg.data_dir, mgr.codex.list, mgr.team.is_worker),
        mgr.check_lead,
    )


ProjectSessionsDep = Annotated[ProjectSessionService, Depends(get_project_sessions)]


def origin_ok(cfg: Config, origin: str | None) -> bool:
    # Браузер всегда шлёт Origin для WebSocket и POST; без него — не браузер (curl и т.п.), cookie всё равно нужна.
    return origin is None or origin.rstrip("/") in cfg.allowed_origins


def client_ip(request: Request) -> str:
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "?")


def authed(cfg: Config, token: str | None) -> bool:
    return auth.check_token(cfg.secret_key, token, cfg.auth_user)


def bearer_token(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    return h[7:] if h.lower().startswith("bearer ") else None


def request_token(request: Request) -> str | None:
    """Cookie в обычном браузере, заголовок Authorization — в Telegram Mini App (там cookie ненадёжны)."""
    token = bearer_token(request)
    return token if token is not None else request.cookies.get(auth.COOKIE_NAME)


def require_auth(cfg: ConfigDep, request: Request) -> None:
    if not authed(cfg, request_token(request)):
        raise HTTPException(401, "Нужен вход")


async def get_auth_service(cfg: ConfigDep, limiter: LimiterDep, totp: TotpDep) -> AuthService:
    return AuthService(cfg, limiter, totp)


AuthDep = Annotated[AuthService, Depends(get_auth_service)]


async def get_preferences(state: ContainerDep) -> PreferenceService:
    return state.preferences


PreferencesDep = Annotated[PreferenceService, Depends(get_preferences)]


async def get_files(cfg: ConfigDep, mgr: ManagerDep) -> FileService:
    return FileService(cfg, mgr.delegation.is_artifact, mgr.chat_files.contains)


FilesDep = Annotated[FileService, Depends(get_files)]


async def get_mcp(state: ContainerDep) -> McpService:
    return state.mcp


McpDep = Annotated[McpService, Depends(get_mcp)]


async def get_accounts(mgr: ManagerDep) -> AccountService:
    return AccountService(mgr.accounts, mgr.publish_all, mgr.accounts_changed, mgr.delete_account)


AccountsDep = Annotated[AccountService, Depends(get_accounts)]


async def get_skills(cfg: ConfigDep, mgr: ManagerDep) -> SkillService:
    return SkillService(cfg, mgr.codex.list, mgr.projects.public, mgr.reload_all)


SkillsDep = Annotated[SkillService, Depends(get_skills)]


async def get_limits(mgr: ManagerDep) -> LimitService:
    return LimitService(
        mgr.accounts, mgr.codex_limits, mgr.claude_resets, mgr.limits_cleared, mgr.publish_all
    )


LimitsDep = Annotated[LimitService, Depends(get_limits)]


async def get_sessions(cfg: ConfigDep, mgr: ManagerDep) -> SessionService:
    return SessionService(cfg, mgr)


SessionsDep = Annotated[SessionService, Depends(get_sessions)]


async def get_session_queries(
    cfg: ConfigDep, mgr: ManagerDep, jobs: JobsDep, scenarios: ScenariosDep
) -> SessionQueryService:
    return SessionQueryService(cfg, mgr, jobs, scenarios)


SessionQueryDep = Annotated[SessionQueryService, Depends(get_session_queries)]


async def get_jobs_service(mgr: ManagerDep, jobs: JobsDep) -> JobService:
    return JobService(mgr.accounts, jobs)


JobServiceDep = Annotated[JobService, Depends(get_jobs_service)]
