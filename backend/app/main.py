"""HTTP API и WebSocket."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import time
from urllib.parse import quote
import os
import re
import socket
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import claude_agent_sdk as sdk
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .config import ENV_PATH, PERMISSION_MODES, load_config, norm_path
from . import auth, sessinfo, skills, mcp, filesystem, gitops, services, marketplace, addons, providers, theme_assets, ui_prefs
from . import argus
from .accounts import cli_binary, read_json, save_json
from .cli_updates import CliUpdates
from .limit_resets import ResetError
from .limit_waits import MANUAL_NOTE
from .codex import codex_models
from .codex_app import codex_modes
from .browser import Browser, BrowserError
from .chat_files import IMAGE_TYPES, AUDIO_TYPES, VIDEO_TYPES
from .delegation import Call as DelegationCall, Team as DelegationTeam
from .team import Call as TeamCall
from .projects_migrate import log_summary, migrate as migrate_projects, needs_migration
from .webapp_tasks import RETRY_REASONS, RETRY_SCOPES, WebAppTasks
from .runner import Conn, Manager
from .storage import Storage, StorageError
from .scenarios import api as scenarios_api
from .scenarios.engine import Scenarios
from .terminal import TerminalAccess
from .updater import UpdateError, Updater, build_id

log = logging.getLogger(__name__)

cfg = load_config()
# Однократный переход: папки чатов → проекты, простые чаты → data/chats. Ничего не удаляет.
if needs_migration(cfg):
    try:
        log_summary(migrate_projects(cfg))
    except Exception:
        log.exception("Не удалось перенести данные к проектам — работаем на старых данных")
mgr = Manager(cfg, ENV_PATH)
ui_prefs.configure(cfg.data_dir, mgr.publish_all)
addons.configure(cfg.data_dir)
argus.configure(cfg.data_dir)
theme_assets.configure(cfg.data_dir)
mcp.sync_config = lambda: mgr.accounts.sync_files("codex")
browser = Browser(cfg)
mgr.browser = browser
browser.agent_busy = lambda sid: bool((worker := mgr.workers.get(sid)) and (worker.busy or not worker.queue.empty()))
# Claude and Codex of one shared chat use the chat's window; other sessions and job runs get their own.
browser.lane_of = lambda sid: chat.sid if (chat := mgr.conversations.owners.get(sid)) else sid


def report_job_result(sid, command):
    tasks = next((t for t in jobs.values() if t.owns(sid)), None)
    if tasks is None:
        raise BrowserError("not_a_job", "report_result доступен только запускам заданий WebApp")
    outcome, summary = command.get("outcome"), command.get("summary")
    if outcome not in ("completed", "partial", "blocked", "error") or not isinstance(summary, str) or not summary.strip():
        raise BrowserError("invalid_result", "Нужны outcome completed/partial/blocked/error и непустой summary")
    retryable = command.get("retryable", False)
    reason, scope = command.get("retry_reason"), command.get("retry_scope")
    if (type(retryable) is not bool or (retryable and (outcome == "completed" or reason not in RETRY_REASONS))
            or (scope is not None and scope not in RETRY_SCOPES)):
        raise BrowserError("invalid_result", "Для автоповтора нужна временная причина и допустимый retry_scope")
    result = {"outcome": outcome, "summary": summary[:4000], "at": time.time()}
    if "retryable" in command:
        result.update(retryable=retryable, retry_reason=reason if retryable else None, retry_scope=scope)
    try:
        tasks.record_result(sid, result)
    except ValueError as exc:
        raise BrowserError("result_frozen", str(exc)) from None
    return {"status": "result_recorded", "task_result": result}


browser.report_result = report_job_result
browser.on_wait_change = lambda: mgr.publish_all({"type": "jobs_changed"})
# Задания по расписанию выполняет сам сервер WebApp: Claude — через Claude Code CLI, Codex — через Codex CLI.
jobs = {engine: WebAppTasks(cfg, mgr, engine) for engine in ("claude", "codex", "api")}
# Сценарии: конвейеры агентов (Linear → ветка → review-loop → «ОК» → публикация), см. SCENARIOS.md.
scenarios = Scenarios(cfg, mgr)
scenarios_api.configure(scenarios)
mgr.limit_waits.skip = lambda sid: any(t.owns(sid) for t in jobs.values()) or scenarios.session_link(sid) is not None
limiter = auth.LoginLimiter()
totp = auth.TotpVerifier(cfg.totp_secret) if cfg.totp_secret else None
terminal = TerminalAccess()

FALLBACK_MODELS = [
    {"value": "default", "displayName": "По умолчанию", "description": "Модель из настроек Claude Code",
     "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]},
    {"value": "opus", "displayName": "Opus", "description": "", "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]},
    {"value": "sonnet", "displayName": "Sonnet", "description": "", "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]},
    {"value": "haiku", "displayName": "Haiku", "description": "", "supportedEffortLevels": []},
]
MODELS_CACHE = cfg.data_dir / "models.json"


def cached_models() -> list[dict]:
    try:
        return json.loads(MODELS_CACHE.read_text("utf-8")) or FALLBACK_MODELS
    except (OSError, ValueError):
        return FALLBACK_MODELS


async def refresh_models() -> bool:
    """Список моделей берём у самого Claude Code — тот же, что в Desktop (/model)."""
    try:
        account = mgr.accounts.for_engine("claude")
        opts = sdk.ClaudeAgentOptions(cwd=str(cfg.data_dir), cli_path=cli_binary("claude", cfg.cli_path),
                                      permission_mode="default", env=account.sdk_env(), stderr=lambda _: None)
        async with sdk.ClaudeSDKClient(options=opts) as client:
            info = await client.get_server_info() or {}
        models = [{k: m.get(k) for k in ("value", "resolvedModel", "displayName", "description",
                                         "supportedEffortLevels", "supportsEffort")} for m in info.get("models") or []]
        if models:
            MODELS_CACHE.write_text(json.dumps(models, ensure_ascii=False, indent=1), "utf-8")
            log.info("Модели Claude Code: %s", ", ".join(m["value"] for m in models))
            return True
    except Exception as e:
        log.warning("Не удалось получить список моделей: %s", e)
    return False


updater = Updater(mgr.publish_all, lambda: bool(mgr.running() or mgr.background()), cli=CliUpdates(mgr, refresh_models))
storage = Storage(mgr, cfg.data_dir)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

@asynccontextmanager
async def lifespan(_: FastAPI):
    # Агенты, пережившие прошлый сервер, — до возобновления чатов: иначе у сессии будет два процесса.
    await asyncio.to_thread(mgr.processes.reap)
    await mgr.start_accounts()
    # ходы чатов и фоновые субагенты, оборванные перезапуском сервера, продолжают работу
    recovery = asyncio.create_task(mgr.resume_interrupted())
    mgr.limit_waits.start()  # чаты, остановленные лимитом подписки, продолжатся после сброса
    for tasks in jobs.values():
        tasks.start()
    scenarios.start_loop()
    asyncio.create_task(refresh_models())
    update_checks = asyncio.create_task(updater.loop())
    # Виджет Argus включён — поднять Argus в трее, если он ещё не запущен.
    asyncio.create_task(asyncio.to_thread(argus.autostart))
    yield
    recovery.cancel()
    await asyncio.gather(recovery, return_exceptions=True)
    update_checks.cancel()
    for tasks in jobs.values():
        await tasks.shutdown()
    await scenarios.shutdown()
    await mgr.shutdown()
    await browser.close()

app = FastAPI(title="Claude Web", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

# --- безопасность ---
def origin_ok(origin: str | None) -> bool:
    # Браузер всегда шлёт Origin для WebSocket и POST; без него — не браузер (curl и т.п.), cookie всё равно нужна.
    return origin is None or origin.rstrip("/") in cfg.allowed_origins

def client_ip(request: Request) -> str:
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "?")

def authed(token: str | None) -> bool:
    return auth.check_token(cfg.secret_key, token, cfg.auth_user)

@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method not in SAFE_METHODS and not origin_ok(request.headers.get("origin")):
        return JSONResponse({"detail": "Недопустимый Origin"}, status_code=403)
    response = await call_next(request)
    # Неизменяемые файлы (шрифты тем по коммиту) сами задают долгий кеш; всё остальное — no-store.
    response.headers.setdefault("Cache-Control", "no-store")
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response

def bearer_token(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    return h[7:] if h.lower().startswith("bearer ") else None

def request_token(request: Request) -> str | None:
    """Cookie в обычном браузере, заголовок Authorization — в Telegram Mini App (там cookie ненадёжны)."""
    token = bearer_token(request)
    return token if token is not None else request.cookies.get(auth.COOKIE_NAME)

def require_auth(request: Request) -> None:
    if not authed(request_token(request)):
        raise HTTPException(401, "Нужен вход")

app.include_router(mcp.router, dependencies=[Depends(require_auth)])
app.include_router(marketplace.router, dependencies=[Depends(require_auth)])
app.include_router(addons.router, dependencies=[Depends(require_auth)])
app.include_router(argus.router, dependencies=[Depends(require_auth)])
app.include_router(ui_prefs.router, dependencies=[Depends(require_auth)])
app.include_router(scenarios_api.router, dependencies=[Depends(require_auth)])
# Без входа: только уже скачанные шрифты тем, см. theme_assets.py.
app.include_router(theme_assets.router)

# --- вход ---
class LoginIn(BaseModel):
    username: str
    password: str
    code: str = ""

@app.get("/api/health")
async def health() -> dict:
    # build — версия собранного интерфейса: открытая вкладка сравнивает её со своей и перезагружается.
    return {"ok": True, "build": build_id(), "updating": updater.updating}

@app.get("/api/auth/me")
async def me(request: Request) -> dict:
    return {"authenticated": authed(request_token(request)), "totp": totp is not None,
            "telegram": bool(cfg.tg_bot_token and cfg.tg_allowed_ids)}

@app.post("/api/auth/login")
async def login(body: LoginIn, request: Request, response: Response) -> dict:
    ip = client_ip(request)
    if limiter.blocked(ip):
        raise HTTPException(429, "Слишком много попыток, попробуйте позже")
    ok_user = body.username.strip() == cfg.auth_user
    ok_pass = await asyncio.to_thread(auth.verify_password, body.password, cfg.auth_password_hash)
    ok_code = totp.verify(body.code) if (totp and ok_user and ok_pass) else totp is None
    if not (ok_user and ok_pass and ok_code):
        limiter.fail(ip)
        log.warning("Неудачный вход с %s", ip)
        await asyncio.sleep(1)
        raise HTTPException(401, "Неверный логин, пароль или код")
    limiter.success(ip)
    ttl = cfg.session_days * 86400
    response.set_cookie(auth.COOKIE_NAME, auth.make_token(cfg.secret_key, cfg.auth_user, ttl, mfa=totp is not None), max_age=int(ttl),
                        httponly=True, secure=cfg.cookie_secure, samesite="strict", path="/")
    log.info("Вход с %s", ip)
    return {"ok": True}

class TelegramIn(BaseModel):
    init_data: str

@app.post("/api/auth/telegram")
async def login_telegram(body: TelegramIn, request: Request) -> dict:
    ip = client_ip(request)
    if not (cfg.tg_bot_token and cfg.tg_allowed_ids):
        raise HTTPException(404, "Вход через Telegram не настроен")
    if limiter.blocked(ip):
        raise HTTPException(429, "Слишком много попыток, попробуйте позже")
    user = auth.verify_telegram_init_data(body.init_data, cfg.tg_bot_token)
    if not user or user.get("id") not in cfg.tg_allowed_ids:
        limiter.fail(ip)
        log.warning("Отказ во входе через Telegram с %s (id=%s)", ip, (user or {}).get("id"))
        raise HTTPException(403, "Этот Telegram-аккаунт не допущен")
    limiter.success(ip)
    log.info("Вход через Telegram: id=%s", user.get("id"))
    return {"token": auth.make_token(cfg.secret_key, cfg.auth_user, 86400, telegram_id=user["id"])}

@app.post("/api/auth/logout")
async def logout(request: Request, response: Response) -> dict:
    terminal.logout(request.cookies.get(auth.COOKIE_NAME))
    terminal.logout(bearer_token(request))
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}

# --- обновления OMNEX и CLI ---
@app.get("/api/update", dependencies=[Depends(require_auth)])
async def update_status() -> dict:
    return updater.public()

@app.post("/api/update/check", dependencies=[Depends(require_auth)])
async def update_check() -> dict:
    return await updater.check(force=True)

@app.post("/api/update/apply", dependencies=[Depends(require_auth)])
async def update_apply(target: Literal["omnex", "codex", "claude"] = "omnex") -> dict:
    try:
        await updater.apply(target)
    except UpdateError as e:
        raise HTTPException(409, str(e)) from None
    return updater.public()

# --- хранилище истории чатов: перенос папок CLI на другой диск ---
class StorageMove(BaseModel):
    root: str | None = None  # пусто — вернуть папки на прежнее место

@app.get("/api/storage", dependencies=[Depends(require_auth)])
async def storage_info() -> dict:
    return await asyncio.to_thread(storage.info)

@app.post("/api/storage/move", dependencies=[Depends(require_auth)])
async def storage_move(body: StorageMove) -> dict:
    try:
        return await storage.start(body.root)
    except (StorageError, OSError) as e:
        raise HTTPException(409, str(e)) from None

# --- проекты и сессии ---
@app.get("/api/meta", dependencies=[Depends(require_auth)])
async def meta(request: Request) -> dict:
    return {"models": cached_models(), "codex_models": await asyncio.to_thread(codex_models), "efforts": ["low", "medium", "high", "xhigh", "max"],
            "modes": list(PERMISSION_MODES), "codex_modes": list(codex_modes()), "default_model": cfg.model,
            "default_mode": cfg.permission_mode, "roots": list(cfg.project_roots), "supports_delegation": True,
            "terminal": not request.headers.get("authorization") and terminal.authorized(cfg, request.cookies.get(auth.COOKIE_NAME)),
            "terminal_telegram": terminal.telegram_authorized(cfg, bearer_token(request)),
            # имя рабочего ПК для интерфейса; PC_NAME в .env задаёт понятное имя вместо системного
            "host": os.getenv("PC_NAME", "").strip() or socket.gethostname()}

def _scan_known_folders() -> list[dict]:
    """Старый плоский список папок из PROJECT_ROOTS и их подпапок — для подсказок в пикерах."""
    out = []
    for root in cfg.project_roots:
        r = Path(root)
        if not r.is_dir():
            continue
        out.append({"path": str(r), "name": r.name or str(r), "root": True})
        for d in sorted(r.iterdir(), key=lambda p: p.name.lower()):
            if d.is_dir() and not d.name.startswith("."):
                out.append({"path": str(d), "name": d.name, "root": False})
    return out


@app.get("/api/projects/known-folders", dependencies=[Depends(require_auth)])
async def projects_known_folders() -> list[dict]:
    return await asyncio.to_thread(_scan_known_folders)


@app.get("/api/projects", dependencies=[Depends(require_auth)])
async def projects_list() -> list[dict]:
    """Проекты с папками (data/projects.json)."""
    return mgr.projects.public()


class ProjectIn(BaseModel):
    name: str | None = None  # не задано — имя по первой папке
    folders: list[str] = []


class ProjectName(BaseModel):
    name: str


class ProjectFolder(BaseModel):
    path: str


class ProjectHidden(BaseModel):
    hidden: bool
    at: int | None = None  # вернуть прежний момент скрытия (отмена повторного удаления)


@app.post("/api/projects", dependencies=[Depends(require_auth)])
async def project_create(body: ProjectIn) -> dict:
    try:
        return mgr.projects.create(body.name, body.folders)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.patch("/api/projects/{project_id}", dependencies=[Depends(require_auth)])
async def project_rename(project_id: str, body: ProjectName) -> dict:
    try:
        return mgr.projects.update(project_id, body.name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


def _folder_in_use(path: str) -> bool:
    """Есть ли чаты, рабочая папка которых — эта папка (любого движка)."""
    key = norm_path(path)
    for chat in mgr.conversations.chats.values():
        if chat.data.get("deleted"):
            continue
        folder = chat.data.get("folder", chat.data.get("cwd"))
        if folder and norm_path(folder) == key:
            return True
    for row in mgr.codex.list():
        if row.get("cwd") and norm_path(row["cwd"]) == key and not mgr.team.is_worker(row["id"]):
            return True
    for file in (cfg.data_dir / "api_sessions").glob("*.json"):
        data = read_json(file, None)
        if (isinstance(data, dict) and data.get("cwd") and norm_path(data["cwd"]) == key
                and not mgr.team.is_worker(file.stem)):
            return True
    return False


def _detach_project(project_id: str) -> None:
    """Снять проект с чатов: они остаются на месте со своими папками, но вне проекта."""
    mgr.conversations.detach_project(project_id)
    for folder in (cfg.data_dir / "codex", cfg.data_dir / "api_sessions"):
        for file in folder.glob("*.json"):
            data = read_json(file, None)
            if isinstance(data, dict) and data.get("projectId") == project_id:
                data["projectId"] = None
                save_json(file, data)


@app.delete("/api/projects/{project_id}", dependencies=[Depends(require_auth)])
async def project_delete(project_id: str) -> dict:
    if not mgr.projects.exists(project_id):
        raise HTTPException(404, "Проект не найден")
    _detach_project(project_id)
    mgr.projects.delete(project_id)
    return {"ok": True}


@app.post("/api/projects/{project_id}/folders", dependencies=[Depends(require_auth)])
async def project_add_folder(project_id: str, body: ProjectFolder) -> dict:
    try:
        return mgr.projects.add_folder(project_id, body.path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.delete("/api/projects/{project_id}/folders", dependencies=[Depends(require_auth)])
async def project_remove_folder(project_id: str, path: str) -> dict:
    project = mgr.projects.get(project_id)
    if project is None:
        raise HTTPException(400, "Проект не найден")
    key = norm_path(path)
    target = next((folder for folder in project["folders"] if norm_path(folder["path"]) == key), None)
    if target is None:
        raise HTTPException(400, "Папки нет в проекте")
    if target["primary"]:
        raise HTTPException(400, "Нельзя убрать основную папку — сначала назначьте основную другую")
    if _folder_in_use(path):
        raise HTTPException(409, "В папке есть чаты — сначала перенесите их в другую папку")
    try:
        return mgr.projects.remove_folder(project_id, path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/projects/{project_id}/primary", dependencies=[Depends(require_auth)])
async def project_set_primary(project_id: str, body: ProjectFolder) -> dict:
    try:
        return mgr.projects.set_primary(project_id, body.path)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


class ProjectOrchestrator(BaseModel):
    orchestrator: dict | None  # None — новые чаты проекта начинают без режима


@app.put("/api/projects/{project_id}/orchestrator", dependencies=[Depends(require_auth)])
async def project_orchestrator(project_id: str, body: ProjectOrchestrator) -> dict:
    try:
        settings = mgr.check_lead(body.orchestrator) if body.orchestrator else None
        return mgr.projects.set_orchestrator(project_id, settings)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/projects/{project_id}/hidden", dependencies=[Depends(require_auth)])
async def project_hide(project_id: str, body: ProjectHidden) -> dict:
    try:
        return mgr.projects.set_hidden(project_id, body.hidden, body.at)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


def _session_dict(s: sdk.SDKSessionInfo, running: set[str], accounts: dict) -> dict:
    return {"id": s.session_id, "title": s.custom_title or s.summary or s.first_prompt or "Без названия",
            "cwd": s.cwd, "updated": s.last_modified, "created": s.created_at, "branch": s.git_branch,
            "running": s.session_id in running, "accounts": accounts, "profile": accounts["claude"], "engine": "claude"}


def _listed_workspace(cwd: str | None) -> bool:
    return cfg.path_allowed(cwd) and not sessinfo.is_internal_workspace(cwd, cfg.data_dir)


def _folder_valid(folder: str | None) -> bool:
    """Папка чата: разрешена, существует и не служебный каталог OMNEX."""
    if not folder or not cfg.path_allowed(folder) or not os.path.isdir(folder):
        return False
    return not Path(norm_path(folder)).is_relative_to(Path(norm_path(str(cfg.data_dir))))


@app.get("/api/sessions", dependencies=[Depends(require_auth)])
async def sessions(cwd: str | None = None, limit: int | None = None, projectId: str | None = None) -> list[dict]:
    """Сессии всех движков. projectId=null — только чаты без проекта."""
    if cwd is not None and not cfg.path_allowed(cwd):
        raise HTTPException(403, "Папка не разрешена")
    items = await asyncio.to_thread(sessinfo.list_sessions, cwd, None)
    items = [s for s in items if _listed_workspace(s.cwd) and not mgr.team.is_worker(s.session_id)]
    await asyncio.to_thread(mgr.accounts._scan_desktop)
    running = mgr.running()
    out = [_session_dict(s, running, mgr.account_ids(s.session_id)) for s in items]
    codex_sessions = await asyncio.to_thread(mgr.codex.list)
    for c in codex_sessions:
        if c["empty"] or mgr.team.is_worker(c["id"]) or not _listed_workspace(c["cwd"]) or (cwd is not None and os.path.normcase(os.path.normpath(c["cwd"])) != os.path.normcase(os.path.normpath(cwd))):
            continue
        accounts = mgr.account_ids(c["id"])
        out.append({"id": c["id"], "title": c["title"], "cwd": c["cwd"], "updated": c["updated"], "created": c["created"],
                    "branch": None, "running": c["id"] in running, "accounts": accounts,
                    "profile": accounts["claude"], "engine": "codex"})
    out = [s for s in out if s["id"] not in mgr.conversations.owners]
    out.extend(s for s in mgr.conversations.session_list() if _listed_workspace(s["cwd"])
               and (cwd is None or os.path.normcase(os.path.normpath(s["cwd"])) == os.path.normcase(os.path.normpath(cwd))))
    # Проект: из данных чата, а для нативных сессий — по папке.
    for s in out:
        if not s.get("projectId"):
            project = mgr.projects.find_by_folder(s.get("folder", s.get("cwd")))
            # Новый чат в папке скрытого проекта остаётся в «Чатах», иначе он пропал бы из панели.
            if project and project["hidden"] and s["id"] in mgr.conversations.chats:
                project = None
            s["projectId"] = project["id"] if project else None
    if projectId is not None:
        wanted = None if projectId in ("null", "none", "") else projectId
        out = [s for s in out if (s.get("projectId") or None) == wanted]
    # Чаты запусков показываются внутри своего задания, а не в общем списке
    links = await asyncio.to_thread(_job_links, codex_sessions)
    scenario_links = scenarios.session_links()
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


def _job_links(codex_sessions: list[dict]) -> dict[str, dict]:
    return {**jobs["claude"].run_links(), **jobs["codex"].run_links(codex_sessions), **jobs["api"].run_links()}

class NewSession(BaseModel):
    cwd: str | None = None
    engine: Literal["claude", "codex", "api"] = "claude"
    projectId: str | None = None

@app.post("/api/sessions", dependencies=[Depends(require_auth)])
async def new_session(body: NewSession) -> dict:
    folder = body.cwd or None
    project_id = body.projectId or None
    if project_id:
        if mgr.projects.get(project_id) is None:
            raise HTTPException(400, "Проект не найден")
        folder = folder or mgr.projects.primary_of(project_id)
        if not folder or not mgr.projects.contains(project_id, folder):
            raise HTTPException(400, "Папка не входит в проект")
    elif folder and not _folder_valid(folder):
        raise HTTPException(400, "Папка не существует или не разрешена")
    else:
        # Проводник, Argus и дополнения передают только папку: чат сразу попадает в её проект.
        project = mgr.projects.find_by_folder(folder)
        project_id = project["id"] if project and not project["hidden"] else None
    sid = str(uuid.uuid4())
    chat = mgr.conversations.create(sid, folder, body.engine, project_id=project_id)
    accounts = chat.account_ids()
    return {"id": sid, "cwd": chat.data["cwd"], "folder": chat.data["folder"],
            "projectId": chat.data.get("projectId"),
            "accounts": accounts, "profile": accounts["claude"], "engine": body.engine}


class SessionFolder(BaseModel):
    cwd: str | None = None
    projectId: str | None = None


def _resolve_session_folder(chat, body: SessionFolder) -> tuple[str | None, str | None]:
    """Папка и проект чата после PATCH: не переданные поля остаются как были."""
    fields = body.model_fields_set
    current_project = chat.data.get("projectId") or None
    current_folder = chat.data.get("folder")
    project_id = (body.projectId or None) if "projectId" in fields else current_project
    if "cwd" in fields:
        folder = body.cwd or None
    elif project_id and project_id != current_project:
        folder = mgr.projects.primary_of(project_id)
    elif project_id:
        folder = current_folder or mgr.projects.primary_of(project_id)
    else:
        folder = current_folder
    if project_id:
        if mgr.projects.get(project_id) is None:
            raise HTTPException(400, "Проект не найден")
        if not folder or not mgr.projects.contains(project_id, folder):
            raise HTTPException(400, "Папка не входит в проект")
    elif folder is not None and not _folder_valid(folder):
        raise HTTPException(400, "Папка не существует или не разрешена")
    return folder, project_id


@app.patch("/api/sessions/{sid}/folder", dependencies=[Depends(require_auth)])
async def session_folder(sid: str, body: SessionFolder) -> dict:
    try:
        chat = mgr.conversations.get(sid)
    except ValueError:
        raise HTTPException(404, "Сессия не найдена") from None
    if chat is None:
        # Нативная сессия Claude/Codex (или старый чат Codex) ещё не общий чат: превращаем её
        # в чат приложения, чтобы у неё появились папка и проект.
        native = mgr.codex.exists(sid) or await asyncio.to_thread(sessinfo.get_session_info, sid) is not None
        if not native:
            raise HTTPException(404, "Сессия не найдена")
        try:
            chat = await mgr.conversations.promote(sid, None)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    if chat is None or not cfg.path_allowed(chat.data["cwd"]):
        raise HTTPException(404, "Сессия не найдена")
    folder, project_id = _resolve_session_folder(chat, body)
    try:
        if chat.items:
            # Смена папки/проекта у непустого чата: воркеры останавливаются, cwd обновляется,
            # Claude получает новую нативную сессию, Codex продолжает тред в новой папке.
            await chat.move(folder, project_id)
        else:
            chat.set_folder(folder, project_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return chat.snapshot()


class AgentIn(BaseModel):
    engine: Literal["claude", "codex", "api"]
    cwd: str | None = None


@app.post("/api/sessions/{sid}/agent", dependencies=[Depends(require_auth)])
async def select_agent(sid: str, body: AgentIn) -> dict:
    try:
        chat = await mgr.conversations.promote(sid, body.cwd)
        if not cfg.path_allowed(chat.data["cwd"]):
            raise ValueError("Папка проекта не разрешена")
        chat.select(body.engine)
        return chat.snapshot()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None

# --- офис агентов ---
@app.get("/api/activity", dependencies=[Depends(require_auth)])
async def activity() -> dict:
    """Кто из агентов чем занят: все чаты и аккаунты, субагенты, расход лимита за ход."""
    return mgr.activity.snapshot()


# --- аккаунты CLI ---
@app.get("/api/limits/codex", dependencies=[Depends(require_auth)])
async def codex_limits(account: str | None = None) -> dict:
    try:
        selected = mgr.accounts.require(account, "codex") if account else mgr.accounts.for_engine("codex")
        await asyncio.to_thread(mgr.accounts.prepare, selected)
        return {"limits": await mgr.codex_limits.get(selected)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(500, "Не удалось прочитать настройки аккаунта") from None


@app.get("/api/limits/claude/resets", dependencies=[Depends(require_auth)])
async def claude_limit_resets(account: str | None = None) -> dict:
    """Неиспользованные сбросы лимитов подписки Claude (команда /limit-reset в Claude Code)."""
    try:
        selected = mgr.accounts.require(account, "claude") if account else mgr.accounts.for_engine("claude")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"resets": await mgr.claude_resets.get(selected)}


class LimitResetIn(BaseModel):
    account: str | None = None
    grant: str


@app.post("/api/limits/claude/resets", dependencies=[Depends(require_auth)])
async def use_claude_limit_reset(body: LimitResetIn) -> dict:
    """Применяет сброс лимитов. Необратимо: вызывается только кнопкой с подтверждением."""
    try:
        selected = mgr.accounts.require(body.account, "claude") if body.account else mgr.accounts.for_engine("claude")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    try:
        done = await mgr.claude_resets.use(selected, body.grant)
        mgr.limits_cleared(selected.id, done["cleared"], done["weeklyResetsAt"])
        return {"message": done["message"]}
    except ResetError as exc:
        raise HTTPException(409, str(exc)) from None
    finally:
        mgr.publish_all({"type": "limit_resets", "id": selected.id, "resets": await mgr.claude_resets.get(selected)})


class AccountName(BaseModel):
    name: str

class AccountCreate(AccountName):
    engine: Literal["claude", "codex"]

class AccountSelection(BaseModel):
    engine: Literal["claude", "codex", "api"]
    id: str

class AccountCode(BaseModel):
    code: str


def local_login(request: Request) -> bool:
    host = request.url.hostname
    if host not in ("localhost", "127.0.0.1", "::1"):
        return False
    try:
        return ipaddress.ip_address(client_ip(request)).is_loopback and not request.headers.get("cf-connecting-ip")
    except ValueError:
        return False


def login_job(account_id: str):
    job = mgr.accounts.jobs.get(account_id)
    if not job:
        raise HTTPException(404, "Вход для аккаунта не запущен")
    return job


@app.get("/api/accounts", dependencies=[Depends(require_auth)])
async def accounts_list() -> dict:
    await mgr.accounts.statuses()
    return mgr.accounts.public()


@app.post("/api/accounts", dependencies=[Depends(require_auth)])
async def accounts_create(body: AccountCreate, request: Request) -> dict:
    local = local_login(request)
    try:
        if body.engine == "codex" and local and not mgr.accounts.local_login_available():
            raise ValueError("Уже выполняется вход Codex через браузер. Завершите или отмените его.")
        account = mgr.accounts.create(body.engine, body.name)
        job = mgr.accounts.login(account, local, mgr.publish_all, mgr.accounts_changed)
        mgr.accounts_changed()
        return job.public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(500, "Не удалось создать папку аккаунта") from None


class ApiAccountCreate(AccountName):
    base_url: str
    token: str


@app.post("/api/accounts/api", dependencies=[Depends(require_auth)])
async def accounts_create_api(body: ApiAccountCreate) -> dict:
    try:
        await mgr.accounts.create_api(body.name, body.base_url, body.token)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    mgr.accounts_changed()
    return mgr.accounts.public()


@app.post("/api/accounts/{account_id}/models", dependencies=[Depends(require_auth)])
async def accounts_refresh_api(account_id: str) -> dict:
    """Перечитать список моделей API-провайдера."""
    try:
        await mgr.accounts.refresh_api(account_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    mgr.accounts_changed()
    return mgr.accounts.public()


class ApiModelSelection(BaseModel):
    model_id: str
    enabled: bool


class ApiManualOnly(BaseModel):
    enabled: bool


@app.put("/api/accounts/{account_id}/models/manual", dependencies=[Depends(require_auth)])
async def accounts_set_manual_model(account_id: str, body: ApiModelSelection) -> dict:
    try:
        mgr.accounts.set_api_model(account_id, body.model_id, body.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(500, "Не удалось сохранить модель") from None
    mgr.accounts_changed()
    return mgr.accounts.public()


@app.put("/api/accounts/{account_id}/models/manual-only", dependencies=[Depends(require_auth)])
async def accounts_set_manual_only(account_id: str, body: ApiManualOnly) -> dict:
    try:
        mgr.accounts.set_api_manual_only(account_id, body.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(500, "Не удалось сохранить настройку") from None
    mgr.accounts_changed()
    return mgr.accounts.public()


@app.post("/api/accounts/default", dependencies=[Depends(require_auth)])
async def account_default(body: AccountSelection) -> dict:
    try:
        mgr.accounts.set_default(body.engine, body.id)
        mgr.accounts_changed()
        return mgr.accounts.public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/accounts/{account_id}/login", dependencies=[Depends(require_auth)])
async def account_login_status(account_id: str) -> dict:
    return login_job(account_id).public()


@app.post("/api/accounts/{account_id}/login/code", dependencies=[Depends(require_auth)])
async def account_login_code(account_id: str, body: AccountCode) -> dict:
    job = login_job(account_id)
    try:
        await job.submit(body.code)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return job.public()


@app.delete("/api/accounts/{account_id}/login", dependencies=[Depends(require_auth)])
async def account_login_cancel(account_id: str) -> dict:
    job = login_job(account_id)
    await job.cancel()
    return job.public()


@app.post("/api/accounts/{account_id}/relogin", dependencies=[Depends(require_auth)])
async def account_relogin(account_id: str, request: Request) -> dict:
    try:
        account = mgr.accounts.require(account_id)
        return mgr.accounts.login(account, local_login(request), mgr.publish_all, mgr.accounts_changed).public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.patch("/api/accounts/{account_id}", dependencies=[Depends(require_auth)])
async def account_rename(account_id: str, body: AccountName) -> dict:
    try:
        mgr.accounts.rename(account_id, body.name)
        mgr.accounts_changed()
        return mgr.accounts.public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.delete("/api/accounts/{account_id}", dependencies=[Depends(require_auth)])
async def account_delete(account_id: str) -> dict:
    try:
        await mgr.delete_account(account_id)
        return mgr.accounts.public()
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, TimeoutError):
        raise HTTPException(500, "Не удалось удалить аккаунт. Повторите попытку.") from None


@app.post("/api/sessions/{sid}/account", dependencies=[Depends(require_auth)])
async def session_account(sid: str, body: AccountSelection) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", sid):
        raise HTTPException(404, "Сессия не найдена")
    try:
        chat = mgr.conversations.get(sid)
        if chat:
            if not cfg.path_allowed(chat.data["cwd"]):
                raise HTTPException(403, "Папка не разрешена")
        else:
            owner = mgr.workers.get(sid)
            is_codex = mgr.codex.exists(sid)
            if ("codex" if is_codex else "claude") != body.engine:
                raise ValueError("Выберите аккаунт движка этого чата")
            if is_codex:
                data = await asyncio.to_thread(mgr.codex.get, sid)
                if not data or not cfg.path_allowed(data.get("cwd")):
                    raise HTTPException(404, "Сессия не найдена")
            elif owner is None:
                await _owned(sid)
            elif not cfg.path_allowed(owner.cwd):
                raise HTTPException(403, "Папка не разрешена")
        return mgr.set_session_account(sid, body.engine, body.id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None

async def _owned(sid: str) -> sdk.SDKSessionInfo:
    info = await asyncio.to_thread(sessinfo.get_session_info, sid)
    if info is None or not cfg.path_allowed(info.cwd):
        raise HTTPException(404, "Сессия не найдена")
    return info

class Rename(BaseModel):
    title: str

@app.patch("/api/sessions/{sid}", dependencies=[Depends(require_auth)])
async def rename(sid: str, body: Rename) -> dict:
    chat = mgr.conversations.get(sid)
    if chat:
        if not cfg.path_allowed(chat.data["cwd"]):
            raise HTTPException(404, "Чат не найден")
        if chat.title_task is not None:
            chat.title_task.cancel()
        chat.data["title"] = body.title.strip()[:200]
        chat.data["titleAuto"] = False  # ручное имя не перезаписывается автоназванием
        chat.save()
        mgr.publish_all({"type": "sessions_changed"})
        return {"ok": True}
    if mgr.codex.exists(sid):
        data = mgr.codex.get(sid) or {}
        data["title"] = body.title.strip()[:200]
        w = mgr.workers.get(sid)
        if w is not None and hasattr(w, "data"):
            w.data["title"] = data["title"]
            data = w.data
        mgr.codex.save(data)
        mgr.publish_all({"type": "sessions_changed"})
        return {"ok": True}
    info = await _owned(sid)
    await asyncio.to_thread(sdk.rename_session, sid, body.title.strip()[:200], info.cwd)
    mgr.publish_all({"type": "sessions_changed"})
    return {"ok": True}

@app.post("/api/sessions/{sid}/compact", dependencies=[Depends(require_auth)])
async def compact_session(sid: str) -> dict:
    try:
        await mgr.compact(sid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}


@app.post("/api/sessions/{sid}/limit-wait/resume", dependencies=[Depends(require_auth)])
async def limit_wait_resume(sid: str) -> dict:
    """Продолжить, не дожидаясь сброса лимита, — тем агентом и профилем, что выбраны в чате сейчас."""
    try:
        chat = mgr.conversations.get(sid)
        await mgr.limit_waits.resume(sid, chat.engine if chat else None, MANUAL_NOTE)
    except ValueError as e:
        raise HTTPException(409, str(e)) from None
    return {"ok": True}


@app.delete("/api/sessions/{sid}/limit-wait", dependencies=[Depends(require_auth)])
async def limit_wait_cancel(sid: str) -> dict:
    """Не продолжать задачу после сброса лимита."""
    mgr.limit_waits.cancel(sid)
    return {"ok": True}


@app.get("/api/sessions/{sid}/caps", dependencies=[Depends(require_auth)])
async def session_caps(sid: str, cwd: str | None = None) -> dict:
    """Скиллы, команды, агенты, MCP и контекст — как их видит Claude Code в этой сессии."""
    try:
        return await asyncio.wait_for(mgr.capabilities(sid, cwd), 60)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except asyncio.TimeoutError:
        raise HTTPException(504, "Claude Code не ответил за 60 с") from None


# --- исполнители сессии: субагенты, фоновые команды, пробуждения (agents.py) ---
@app.get("/api/delegation/team", dependencies=[Depends(require_auth)])
async def delegation_team(cwd: str) -> DelegationTeam:
    try:
        return mgr.delegation.team(cwd)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.put("/api/delegation/team", dependencies=[Depends(require_auth)])
async def delegation_save_team(cwd: str, body: DelegationTeam) -> DelegationTeam:
    try:
        return mgr.delegation.save(cwd, body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.get("/api/delegation/models", dependencies=[Depends(require_auth)])
async def delegation_models(account: str) -> list[dict]:
    try:
        selected = mgr.accounts.require(account)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from None
    if selected.engine == "codex":
        return await asyncio.to_thread(codex_models, selected)
    if selected.engine == "claude":
        models = cached_models()
        return models + [row for row in FALLBACK_MODELS if not any(m["value"] == row["value"] for m in models)]
    return providers.model_list(selected)


@app.post("/api/delegation/agent")
async def delegation_agent(body: DelegationCall, request: Request) -> dict:
    supplied = request.headers.get("authorization", "").encode("utf-8")
    expected = f"Bearer {mgr.delegation.token(body.sid)}".encode("ascii")
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "Нет доступа к делегированию")
    try:
        return await mgr.delegation.call(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/team/agent")
async def team_agent(body: TeamCall, request: Request) -> dict:
    supplied = request.headers.get("authorization", "").encode("utf-8")
    expected = f"Bearer {mgr.team.token(body.sid)}".encode("ascii")
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "Нет доступа к поручениям")
    try:
        return await mgr.team.call(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


def _agent_child(sid: str, agent_id: str) -> str:
    from .agents import valid_id
    if not valid_id(sid) or not valid_id(agent_id):
        raise HTTPException(400, "Недопустимый id")
    child = mgr.agents.resolve_child(sid, agent_id)
    if child is None:
        raise HTTPException(404, "Исполнитель не найден")
    return child


@app.get("/api/sessions/{sid}/agents", dependencies=[Depends(require_auth)])
async def session_agents(sid: str) -> dict:
    from .agents import valid_id
    if not valid_id(sid):
        raise HTTPException(400, "Недопустимый id")
    return await mgr.agents.snapshot(sid)


@app.get("/api/sessions/{sid}/agents/{agent_id}/items", dependencies=[Depends(require_auth)])
async def session_agent_items(sid: str, agent_id: str) -> dict:
    """Лента субагента: живая из памяти или с диска движка (транскрипт / rollout)."""
    await mgr.agents.snapshot(sid)  # узлы с диска для старых чатов
    child = _agent_child(sid, agent_id)
    items = await asyncio.to_thread(mgr.agents.items_of, child, agent_id)
    return {"child": child, "agent": mgr.agents.public(mgr.agents.get(child, agent_id)), "items": items}


@app.post("/api/sessions/{sid}/agents/{agent_id}/stop", dependencies=[Depends(require_auth)])
async def session_agent_stop(sid: str, agent_id: str) -> dict:
    child = _agent_child(sid, agent_id)
    try:
        await mgr.agents.stop(child, agent_id)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except Exception as e:
        log.exception("Остановка исполнителя %s/%s", sid, agent_id)
        raise HTTPException(500, f"Не удалось остановить: {e}") from None
    return {"ok": True}


class SkillIn(BaseModel):
    engine: Literal["claude", "codex"] = "claude"
    scope: str
    cwd: str | None = None
    name: str
    description: str
    body: str
    original: str | None = None


def _skill_cwd(scope: str, cwd: str | None) -> str | None:
    if scope == "project" and (not cwd or not cfg.path_allowed(cwd) or not os.path.isdir(cwd)):
        raise HTTPException(400, "Папка проекта недоступна")
    return cwd


@app.get("/api/skills", dependencies=[Depends(require_auth)])
async def skills_list(cwd: str | None = None, engine: Literal["claude", "codex"] = "claude") -> list[dict]:
    if cwd and not cfg.path_allowed(cwd):
        cwd = None
    return await asyncio.to_thread(skills.list_skills, cwd, engine)


@app.get("/api/skills/all", dependencies=[Depends(require_auth)])
async def skills_all(engine: Literal["claude", "codex"] = "claude") -> dict:
    """Раздел «Скиллы»: личные, всех известных проектов и организации."""
    def collect() -> dict:
        dirs = [s.cwd for s in sessinfo.list_sessions(None, None) if s.cwd and cfg.path_allowed(s.cwd)]
        dirs += [s["cwd"] for s in mgr.codex.list() if s.get("cwd") and cfg.path_allowed(s["cwd"])]
        dirs += [f["path"] for p in mgr.projects.public() for f in p["folders"] if cfg.path_allowed(f["path"])]
        for root in cfg.project_roots:
            r = Path(root)
            if root != "*" and r.is_dir():
                dirs += [str(d) for d in r.iterdir() if d.is_dir() and not d.name.startswith(".")]
        return skills.list_all(dirs, engine)
    return await asyncio.to_thread(collect)


@app.post("/api/skills", dependencies=[Depends(require_auth)])
async def skills_save(body: SkillIn) -> dict:
    if body.scope not in ("user", "project"):
        raise HTTPException(400, "Неизвестная область скилла")
    try:
        res = await asyncio.to_thread(skills.save_skill, body.scope, _skill_cwd(body.scope, body.cwd),
                                      body.name, body.description, body.body, body.original, body.engine)
    except KeyError:
        raise HTTPException(404, "Скилл не найден") from None
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None
    mgr.reload_all()  # работающие сессии подхватят скилл со следующего сообщения
    return res


@app.delete("/api/skills/{scope}/{name}", dependencies=[Depends(require_auth)])
async def skills_delete(scope: str, name: str, cwd: str | None = None, engine: Literal["claude", "codex"] = "claude") -> dict:
    try:
        await asyncio.to_thread(skills.delete_skill, scope, _skill_cwd(scope, cwd), name, engine)
    except KeyError:
        raise HTTPException(404, "Скилл не найден") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    mgr.reload_all()
    return {"ok": True}


# ---------- определения агентов: субагенты Claude и роли Codex (agent_defs.py) ----------
from . import agent_defs  # noqa: E402

agent_defs.codex_homes = lambda: [a.home for a in list(mgr.accounts.items.values())
                                  if a.engine == "codex" and a.kind == "managed" and a.id not in mgr.accounts.deleting]
agent_defs.sync_config = lambda: mgr.accounts.sync_files("codex")


class AgentDefIn(BaseModel):
    engine: Literal["claude", "codex"] = "claude"
    scope: Literal["user", "project"]
    cwd: str | None = None
    name: str
    description: str
    prompt: str
    fields: dict[str, Any] = {}
    original: str | None = None


class CodexAgentSettingsIn(BaseModel):
    enabled: bool = True
    max_threads: int | None = None
    max_depth: int | None = None


@app.get("/api/agent-defs", dependencies=[Depends(require_auth)])
async def agent_defs_list(cwd: str | None = None, engine: Literal["claude", "codex"] = "claude") -> list[dict]:
    if cwd and not cfg.path_allowed(cwd):
        cwd = None
    return await asyncio.to_thread(agent_defs.list_defs, cwd, engine)


@app.get("/api/agent-defs/all", dependencies=[Depends(require_auth)])
async def agent_defs_all(engine: Literal["claude", "codex"] = "claude") -> dict:
    """Раздел «Скиллы → Агенты»: личные агенты и агенты всех известных проектов."""
    def collect() -> dict:
        dirs = [s.cwd for s in sessinfo.list_sessions(None, None) if s.cwd and cfg.path_allowed(s.cwd)]
        dirs += [s["cwd"] for s in mgr.codex.list() if s.get("cwd") and cfg.path_allowed(s["cwd"])]
        dirs += [f["path"] for p in mgr.projects.public() for f in p["folders"] if cfg.path_allowed(f["path"])]
        for root in cfg.project_roots:
            r = Path(root)
            if root != "*" and r.is_dir():
                dirs += [str(d) for d in r.iterdir() if d.is_dir() and not d.name.startswith(".")]
        return agent_defs.list_all(dirs, engine)
    return await asyncio.to_thread(collect)


@app.get("/api/agent-defs/codex-settings", dependencies=[Depends(require_auth)])
async def agent_defs_codex_settings() -> dict:
    try:
        return await asyncio.to_thread(agent_defs.codex_settings)
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None


@app.post("/api/agent-defs/codex-settings", dependencies=[Depends(require_auth)])
async def agent_defs_codex_settings_save(body: CodexAgentSettingsIn) -> dict:
    try:
        res = await asyncio.to_thread(agent_defs.save_codex_settings, body.enabled, body.max_threads, body.max_depth)
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None
    mgr.reload_all()
    return res


@app.post("/api/agent-defs", dependencies=[Depends(require_auth)])
async def agent_defs_save(body: AgentDefIn) -> dict:
    try:
        res = await asyncio.to_thread(agent_defs.save, body.engine, body.scope, _skill_cwd(body.scope, body.cwd),
                                      body.name, body.description, body.prompt, body.fields, body.original)
    except KeyError:
        raise HTTPException(404, "Агент не найден") from None
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None
    mgr.reload_all()  # Claude Code и так следит за папками агентов; Codex прочитает роль в новом ходе
    return res


@app.delete("/api/agent-defs/{scope}/{name}", dependencies=[Depends(require_auth)])
async def agent_defs_delete(scope: Literal["user", "project"], name: str, cwd: str | None = None,
                            engine: Literal["claude", "codex"] = "claude") -> dict:
    try:
        await asyncio.to_thread(agent_defs.delete, engine, scope, _skill_cwd(scope, cwd), name)
    except KeyError:
        raise HTTPException(404, "Агент не найден") from None
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None
    mgr.reload_all()
    return {"ok": True}


@app.delete("/api/sessions/{sid}", dependencies=[Depends(require_auth)])
async def delete(sid: str) -> dict:
    chat = mgr.conversations.get(sid)
    if chat:
        if not cfg.path_allowed(chat.data["cwd"]):
            raise HTTPException(404, "Чат не найден")
        if chat.busy:
            raise HTTPException(409, "Чат сейчас работает")
        # Keep native histories and ownership tombstones so children never reappear in the list.
        chat.discard_recovery()
        chat.data["deleted"] = True
        chat.save()
        mgr.limit_waits.cancel(sid)
        mgr.publish_all({"type": "sessions_changed"})
        return {"ok": True}
    if mgr.codex.exists(sid):
        if sid in mgr.workers:
            raise HTTPException(409, "Сессия сейчас работает")
        mgr.codex.delete(sid)
        mgr.limit_waits.cancel(sid)
        mgr.publish_all({"type": "sessions_changed"})
        return {"ok": True}
    info = await _owned(sid)
    if sid in mgr.workers:
        raise HTTPException(409, "Сессия сейчас работает")
    await asyncio.to_thread(sdk.delete_session, sid, info.cwd)
    mgr.limit_waits.cancel(sid)
    mgr.publish_all({"type": "sessions_changed"})
    return {"ok": True}

UPLOADS = cfg.data_dir / "uploads"
UPLOADS.mkdir(parents=True, exist_ok=True)
MAX_UPLOAD = 50 * 1024 * 1024
DL_TTL = 600

def _downloadable(p: Path) -> bool:
    resolved = p.resolve()
    rp = str(resolved)
    return p.is_file() and (cfg.path_allowed(rp) or rp.lower().startswith(str(UPLOADS.resolve()).lower())
                            or mgr.delegation.is_artifact(resolved) or mgr.chat_files.contains(resolved))

@app.post("/api/upload", dependencies=[Depends(require_auth)])
async def upload(request: Request, name: str):
    """Файл для Claude: тело запроса — содержимое файла. Кладём в data/uploads/<дата>/."""
    import re as _re
    from datetime import date
    safe = _re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", Path(name).name).strip(" .")[:150] or "file"
    folder = UPLOADS / date.today().isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"{uuid.uuid4().hex[:6]}-{safe}"
    size = 0
    try:
        with dest.open("wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "Файл больше 50 МБ")
                f.write(chunk)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    if size == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "Пустой файл")
    log.info("Загружен файл %s (%d байт)", dest, size)
    return {"path": str(dest), "name": safe, "size": size}

@app.get("/api/download/link", dependencies=[Depends(require_auth)])
async def download_link(path: str) -> dict:
    """Короткоживущая подписанная ссылка: её можно открыть во внешнем браузере (из Telegram) без входа."""
    p = Path(path).expanduser()
    if not _downloadable(p):
        raise HTTPException(404, "Файл не найден или недоступен")
    payload = auth._b64(json.dumps({"p": str(p.resolve()), "e": int(time.time()) + DL_TTL}).encode())
    sig = auth._b64(hmac.new(cfg.secret_key, b"dl:" + payload.encode(), hashlib.sha256).digest())
    return {"url": f"/api/dl/{payload}.{sig}/{quote(p.name)}", "name": p.name, "size": p.stat().st_size}

@app.get("/api/dl/{token}/{filename}")
async def download(token: str, filename: str):
    from fastapi.responses import FileResponse
    try:
        payload, sig = token.rsplit(".", 1)
        want = auth._b64(hmac.new(cfg.secret_key, b"dl:" + payload.encode(), hashlib.sha256).digest())
        data = json.loads(auth._unb64(payload))
    except ValueError:
        raise HTTPException(404, "Ссылка недействительна") from None
    if not hmac.compare_digest(want, sig) or data.get("e", 0) < time.time():
        raise HTTPException(410, "Ссылка устарела — запросите файл заново")
    p = Path(data["p"])
    if not _downloadable(p):
        raise HTTPException(404, "Файл не найден")
    return FileResponse(p, filename=p.name, headers={"Content-Security-Policy": "default-src 'none'"})

FILE_TYPES = {**IMAGE_TYPES, **VIDEO_TYPES, **AUDIO_TYPES}  # что /api/file отдаёт для показа в чате

@app.get("/api/file", dependencies=[Depends(require_auth)])
async def file(path: str):
    """Картинки, видео и аудио из разрешённых папок и присланного агентом — чтобы показывать их в чате."""
    from fastapi.responses import FileResponse
    p = Path(path).expanduser()
    ctype = FILE_TYPES.get(p.suffix.lower())
    if not ctype or not p.is_file() or not (cfg.path_allowed(str(p)) or mgr.chat_files.contains(p.resolve())):
        raise HTTPException(404, "Файл не найден или недоступен")
    return FileResponse(p, media_type=ctype, headers={"Content-Security-Policy": "default-src 'none'"})

# --- задания по расписанию ---
class JobIn(BaseModel):
    name: str | None = None
    prompt: str | None = None
    cwd: str | None = None
    schedule: dict | None = None
    enabled: bool | None = None
    mode: str | None = None
    model: str | None = None
    retry_policy: dict | None = None
    account: str | None = None

def _check_job_account(account: str | None, engine: str) -> None:
    """Аккаунт задания принадлежит движку; для API-движка нужен хотя бы один провайдер."""
    if account:
        mgr.accounts.require(account, engine)
    elif engine == "api":
        mgr.accounts.for_engine("api")  # понятная ошибка, если провайдеры не добавлены

@app.get("/api/jobs", dependencies=[Depends(require_auth)])
async def jobs_list(engine: Literal["claude", "codex", "api"] = "claude") -> dict:
    return await asyncio.to_thread(jobs[engine].list)

@app.post("/api/jobs", dependencies=[Depends(require_auth)])
async def jobs_create(body: JobIn, engine: Literal["claude", "codex", "api"] = "claude") -> dict:
    try:
        _check_job_account(body.account, engine)
        return {"id": jobs[engine].create(body.model_dump())}
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e)) from None

@app.patch("/api/jobs/{job_id}", dependencies=[Depends(require_auth)])
async def jobs_update(job_id: str, body: JobIn, engine: Literal["claude", "codex", "api"] = "claude") -> dict:
    try:
        _check_job_account(body.account, engine)
        data = body.model_dump()
        if "account" not in body.model_fields_set:
            data.pop("account")
        jobs[engine].update(job_id, data)
    except KeyError:
        raise HTTPException(404, "Задание не найдено") from None
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}

@app.delete("/api/jobs/{job_id}", dependencies=[Depends(require_auth)])
async def jobs_delete(job_id: str, engine: Literal["claude", "codex", "api"] = "claude") -> dict:
    try:
        jobs[engine].delete(job_id)
    except KeyError:
        raise HTTPException(404, "Задание не найдено") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"ok": True}

@app.post("/api/jobs/{job_id}/run", dependencies=[Depends(require_auth)])
async def jobs_run(job_id: str, engine: Literal["claude", "codex", "api"] = "claude") -> dict:
    """«Запустить сейчас»: тот же запуск, что по расписанию, без сдвига расписания."""
    try:
        return {"sid": await jobs[engine].run(job_id)}
    except KeyError:
        raise HTTPException(404, "Задание не найдено") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None

# --- проводник по ПК ---
@app.get("/api/fs/roots", dependencies=[Depends(require_auth)])
async def fs_roots() -> dict:
    """Диски и быстрые места для проводника."""
    return await asyncio.to_thread(filesystem.roots, cfg)

@app.get("/api/fs/list", dependencies=[Depends(require_auth)])
async def fs_list(path: str, hidden: bool = False) -> dict:
    return await asyncio.to_thread(filesystem.listing, cfg, path, hidden)


@app.get("/api/fs/resolve", dependencies=[Depends(require_auth)])
async def fs_resolve(path: str) -> dict:
    return await asyncio.to_thread(filesystem.resolve, cfg, path)


@app.get("/api/fs/preview", dependencies=[Depends(require_auth)])
async def fs_preview(path: str) -> dict:
    return await asyncio.to_thread(filesystem.preview, cfg, path)

class MkdirIn(BaseModel):
    path: str
    name: str

@app.post("/api/fs/mkdir", dependencies=[Depends(require_auth)])
async def fs_mkdir(body: MkdirIn) -> dict:
    name = body.name.strip()
    if (not name or any(ch in name for ch in '<>:"/\\|?*') or any(ord(ch) < 32 for ch in name)
            or name.endswith((".", " ")) or name.split(".")[0].upper() in
            {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}):
        raise HTTPException(400, "Недопустимое имя папки")
    parent = await asyncio.to_thread(filesystem.checked_path, cfg, body.path)
    target = parent / name
    if not cfg.path_allowed(str(target)):
        raise HTTPException(403, "Папка недоступна")
    try:
        target.mkdir(parents=False, exist_ok=False)
    except FileExistsError:
        raise HTTPException(409, "Такая папка уже есть") from None
    except OSError as e:
        raise HTTPException(400, f"Не удалось создать папку: {e.strerror or e}") from None
    return {"path": str(target)}

# --- git: панель инструментов ---
class GitRepos(BaseModel):
    paths: list[str] = []

class GitPath(BaseModel):
    path: str

class GitCheckout(GitPath):
    branch: str
    track: str | None = None
    create: bool = False
    start: str | None = None
    stash: bool = False

class GitBranchDelete(GitPath):
    branch: str
    force: bool = False

class GitSync(GitPath):
    op: Literal["fetch", "pull", "push"]

class GitStage(GitPath):
    files: list[str] = []
    stage: bool = True

class GitCommit(GitPath):
    message: str
    all: bool = False
    amend: bool = False

class GitAction(GitPath):
    action: str
    args: dict = {}

class GitStash(GitPath):
    action: Literal["push", "pop", "apply", "drop"]
    index: int = 0
    message: str = ""

@app.post("/api/git/repos", dependencies=[Depends(require_auth)])
async def git_repos(body: GitRepos) -> list[dict]:
    # Репозиторий проекта может быть в любой из его папок, а не только в папке чата.
    paths = list(body.paths)
    for path in body.paths:
        project = mgr.projects.find_by_folder(path)
        if project:
            paths += [folder["path"] for folder in project["folders"]]
    return await asyncio.to_thread(gitops.repos, cfg, paths)

@app.get("/api/git/status", dependencies=[Depends(require_auth)])
async def git_status(path: str) -> dict:
    return await asyncio.to_thread(gitops.status, cfg, path)

@app.get("/api/git/branches", dependencies=[Depends(require_auth)])
async def git_branches(path: str) -> dict:
    return await asyncio.to_thread(gitops.branches, cfg, path)

@app.get("/api/git/log", dependencies=[Depends(require_auth)])
async def git_log(path: str, ref: str | None = None, skip: int = 0, limit: int = 50, all: bool = False,
                  search: str | None = None, mode: str = "message", file: str | None = None) -> dict:
    return await asyncio.to_thread(gitops.log, cfg, path, ref, skip, limit, all, search, mode, file)

@app.get("/api/git/commit", dependencies=[Depends(require_auth)])
async def git_commit_info(path: str, commit: str) -> dict:
    return await asyncio.to_thread(gitops.commit_info, cfg, path, commit)

@app.get("/api/git/commit-diff", dependencies=[Depends(require_auth)])
async def git_commit_diff(path: str, commit: str, file: str, orig: str | None = None, untracked: bool = False,
                          context: int | None = None, ignore_ws: bool = False, base: str | None = None) -> dict:
    return await asyncio.to_thread(gitops.commit_diff, cfg, path, commit, file, orig, untracked, context, ignore_ws, base)

@app.get("/api/git/compare", dependencies=[Depends(require_auth)])
async def git_compare(path: str, base: str, commit: str) -> dict:
    return await asyncio.to_thread(gitops.compare, cfg, path, base, commit)

@app.get("/api/git/blame", dependencies=[Depends(require_auth)])
async def git_blame(path: str, file: str, rev: str | None = None, ignore_ws: bool = False) -> dict:
    return await asyncio.to_thread(gitops.blame, cfg, path, file, rev, ignore_ws)

@app.get("/api/git/rebase-plan", dependencies=[Depends(require_auth)])
async def git_rebase_plan(path: str, base: str | None = None) -> dict:
    return await asyncio.to_thread(gitops.rebase_plan, cfg, path, base)

@app.get("/api/git/head-message", dependencies=[Depends(require_auth)])
async def git_head_message(path: str) -> dict:
    return await asyncio.to_thread(gitops.head_message, cfg, path)

@app.post("/api/git/action", dependencies=[Depends(require_auth)])
async def git_action(body: GitAction) -> dict:
    return await asyncio.to_thread(gitops.action, cfg, body.path, body.action, body.args)

@app.get("/api/git/show", dependencies=[Depends(require_auth)])
async def git_show(path: str, commit: str) -> dict:
    return await asyncio.to_thread(gitops.show, cfg, path, commit)

@app.get("/api/git/diff", dependencies=[Depends(require_auth)])
async def git_diff(path: str, file: str, orig: str | None = None, untracked: bool = False, mode: str | None = None,
                   context: int | None = None, ignore_ws: bool = False) -> dict:
    return await asyncio.to_thread(gitops.diff, cfg, path, file, orig, untracked, mode, context, ignore_ws)

@app.post("/api/git/checkout", dependencies=[Depends(require_auth)])
async def git_checkout(body: GitCheckout) -> dict:
    return await asyncio.to_thread(gitops.checkout, cfg, body.path, body.branch, body.track, body.create, body.start, body.stash)

@app.post("/api/git/branch/delete", dependencies=[Depends(require_auth)])
async def git_branch_delete(body: GitBranchDelete) -> dict:
    return await asyncio.to_thread(gitops.delete_branch, cfg, body.path, body.branch, body.force)

@app.post("/api/git/sync", dependencies=[Depends(require_auth)])
async def git_sync(body: GitSync) -> dict:
    return await asyncio.to_thread(gitops.sync, cfg, body.path, body.op)

@app.post("/api/git/stage", dependencies=[Depends(require_auth)])
async def git_stage(body: GitStage) -> dict:
    return await asyncio.to_thread(gitops.stage, cfg, body.path, body.files, body.stage)

@app.post("/api/git/commit", dependencies=[Depends(require_auth)])
async def git_commit(body: GitCommit) -> dict:
    return await asyncio.to_thread(gitops.commit, cfg, body.path, body.message, body.all, body.amend)

@app.post("/api/git/stash", dependencies=[Depends(require_auth)])
async def git_stash(body: GitStash) -> dict:
    return await asyncio.to_thread(gitops.stash, cfg, body.path, body.action, body.index, body.message)

# --- службы проектов: локальные серверы и контейнеры ---
class ServiceStop(BaseModel):
    path: str | None = None
    pid: int | None = None
    container: str | None = None

@app.get("/api/services", dependencies=[Depends(require_auth)])
async def services_list(path: str | None = None) -> dict:
    return await asyncio.to_thread(services.services, cfg, path or None)

@app.post("/api/services/stop", dependencies=[Depends(require_auth)])
async def services_stop(body: ServiceStop) -> dict:
    if body.container:
        return await asyncio.to_thread(services.stop_container, cfg, body.path, body.container)
    if body.pid:
        return await asyncio.to_thread(services.stop_process, cfg, body.path, body.pid)
    raise HTTPException(400, "Укажите процесс или контейнер")

# --- браузер: отдельное окно на каждый чат, общий профиль ---
@app.get("/api/browser", dependencies=[Depends(require_auth)])
async def browser_state():
    return browser.state()


@app.post("/api/browser/stop", dependencies=[Depends(require_auth)])
async def browser_stop():
    async with browser.lock:
        browser.stopped = True
        await browser.close()
    return {"ok": True}


@app.post("/api/chat/agent")
async def chat_files_agent(request: Request) -> dict:
    """Инструмент send_files: агент присылает файлы пользователю в чат (мост chat_files_mcp.py)."""
    body = await request.json()
    sid = body.get("sid") if isinstance(body, dict) else None
    if not isinstance(sid, str) or not mgr.chat_files.authorized(sid, request.headers.get("authorization", "")):
        raise HTTPException(401, "Нет доступа к отправке файлов")
    if sid not in mgr.workers:
        raise HTTPException(403, "Нет активной сессии агента")
    try:
        return await asyncio.to_thread(mgr.chat_files.send, body.get("paths"), body.get("caption"))
    except (OSError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/chats/agent")
async def chat_history_agent(request: Request) -> dict:
    """Инструмент chats: история чатов OMNEX по проекту для агента (мост chat_history_mcp.py)."""
    body = await request.json()
    sid = body.get("sid") if isinstance(body, dict) else None
    if not isinstance(sid, str) or not mgr.chat_history.authorized(sid, request.headers.get("authorization", "")):
        raise HTTPException(401, "Нет доступа к истории чатов")
    if sid not in mgr.workers:
        raise HTTPException(403, "Нет активной сессии агента")
    args = {key: value for key, value in body.items() if key != "sid"}
    try:
        return await asyncio.to_thread(mgr.chat_history.query, sid, args)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/api/browser/agent")
async def browser_agent(request: Request):
    # A process-local credential is supplied only to the child MCP bridge.
    supplied = request.headers.get("authorization", "")
    if not hmac.compare_digest(supplied, "Bearer " + browser.secret):
        raise HTTPException(401, "Нет доступа к инструменту браузера")
    body = await request.json()
    sid = body.get("sid")
    if not isinstance(sid, str) or not sid or sid not in mgr.workers:
        raise HTTPException(403, "Нет активной сессии агента")
    try:
        return await browser.action(body.get("command") or {}, sid=sid)
    except Exception as exc:
        command = body.get("command") or {}
        context = browser.context_for(sid, command) if command.get("action") == "upload_files" else {}
        return {**context, "error": str(exc), "code": getattr(exc, "code", "browser_error"),
                "status": "not_performed" if isinstance(exc, BrowserError) else "outcome_unknown"}


@app.websocket("/api/browser/ws")
async def browser_ws(websocket: WebSocket):
    if not origin_ok(websocket.headers.get("origin")):
        await websocket.close(code=4403)
        return
    await websocket.accept()
    sender = None
    viewer = uuid.uuid4().hex
    try:
        # Always consume the auth handshake, including cookie-authenticated clients.
        first = await asyncio.wait_for(websocket.receive_json(), 10)
        if first.get("op") != "auth" or not (authed(first.get("token")) or authed(websocket.cookies.get(auth.COOKIE_NAME))):
            await websocket.close(code=4401)
            return
        try:
            queue = await browser.subscribe(viewer, first.get("lane"))
        except BrowserError as exc:
            if exc.code != "windows_full":
                raise
            await websocket.send_json({"type": "error", "text": str(exc), "code": exc.code})
            await websocket.close(code=4409)  # the panel shows the reason instead of reconnecting
            return

        async def pump():
            while True:
                await websocket.send_json(await queue.get())

        sender = asyncio.create_task(pump())
        while True:
            data = await websocket.receive_json()
            try:
                if data.get("op") == "control":
                    await browser.control(viewer, data.get("take") is True)
                elif data.get("op") == "activity":
                    await browser.activity(viewer)
                elif data.get("op") == "action":
                    await browser.action(data.get("command") or {}, viewer=viewer)
                elif data.get("op") == "ping":
                    browser._put(queue, {"type": "pong"})
                else:
                    raise ValueError("Неизвестная команда")
                browser._put(queue, {"type": "ack", "req": data.get("req")})
            except Exception as exc:
                browser._put(queue, {"type": "error", "text": str(exc), "req": data.get("req")})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        try:
            await websocket.send_json({"type": "error", "text": str(exc)})
            await websocket.close(code=1011)
        except Exception:
            pass
    finally:
        if sender:
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        await browser.unsubscribe(viewer)


@app.post("/api/terminal/unlock")
async def terminal_unlock(request: Request) -> dict:
    origin = request.headers.get("origin")
    if not origin or not origin.startswith("https://") or origin not in cfg.allowed_origins:
        raise HTTPException(403, "Недопустимый Origin")
    token = bearer_token(request)
    if not token or not terminal.telegram_authorized(cfg, token):
        raise HTTPException(401, "Заново откройте Mini App в Telegram")
    if terminal.active:
        raise HTTPException(409, "Терминал уже открыт")
    return {"ticket": terminal.issue_ticket(token, origin)}


@app.websocket("/api/terminal/ws")
async def terminal_ws(websocket: WebSocket) -> None:
    await terminal.connect(websocket, cfg)

@app.websocket("/api/terminal/telegram/ws")
async def terminal_telegram_ws(websocket: WebSocket) -> None:
    await terminal.connect(websocket, cfg, telegram=True)


# --- WebSocket ---
@app.websocket("/api/ws")
async def ws(websocket: WebSocket) -> None:
    if not origin_ok(websocket.headers.get("origin")):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    if not authed(websocket.cookies.get(auth.COOKIE_NAME)):
        # Mini App: токен первым сообщением (не в URL, чтобы не попадал в логи)
        try:
            first = await asyncio.wait_for(websocket.receive_json(), 10)
        except Exception:
            first = {}
        if first.get("op") != "auth" or not authed(first.get("token")):
            await websocket.close(code=4401)
            return
    conn = Conn()
    mgr.connect(conn)

    async def pump() -> None:
        while True:
            await websocket.send_json(await conn.queue.get())

    sender = asyncio.create_task(pump())
    try:
        conn.queue.put_nowait({"type": "hello", "running": sorted(mgr.running()), "limits": mgr.limits_by,
                              "limitWaits": mgr.limit_waits.items,
                              "accountLogins": [job.public() for job in mgr.accounts.jobs.values()],
                              "projects": mgr.projects.public(),
                              "uiPrefs": ui_prefs.public(), "build": build_id(),
                              **mgr.accounts.public()})
        conn.queue.put_nowait(updater.public())
        updater.check_on_open()
        while True:
            data = await websocket.receive_json()
            try:
                await handle(conn, data)
            except (ValueError, KeyError, TypeError) as e:
                conn.queue.put_nowait({"type": "error", "text": str(e), "req": data.get("req")})
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("WebSocket")
    finally:
        sender.cancel()
        mgr.disconnect(conn)

def mount_frontend() -> None:
    """Собранный фронт (frontend/dist) с того же адреса — удобно для туннеля одним портом."""
    from fastapi.staticfiles import StaticFiles
    dist = Path(os.getenv("FRONTEND_DIST", str(Path(__file__).resolve().parents[2] / "frontend" / "dist")))
    if (dist / "index.html").exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
        log.info("Фронт раздаётся из %s", dist)

MEDIA_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}

def _images(raw: Any) -> list[dict]:
    """Проверка вложений: до 10 картинок, до 20 МБ в сумме, только base64 разрешённых типов."""
    if not raw:
        return []
    if not isinstance(raw, list) or len(raw) > 10:
        raise ValueError("Не больше 10 картинок за раз")
    out, total = [], 0
    for im in raw:
        mt, b64 = im.get("media_type"), im.get("data")
        if mt not in MEDIA_TYPES or not isinstance(b64, str) or not b64:
            raise ValueError("Неподдерживаемый формат картинки")
        total += len(b64)
        if total > 20_000_000:
            raise ValueError("Картинки слишком большие")
        try:
            base64.b64decode(b64[:4096] + "=" * (-len(b64[:4096]) % 4), validate=True)
        except ValueError:
            raise ValueError("Повреждённая картинка") from None
        out.append({"media_type": mt, "data": b64})
    return out

def _files(raw: Any) -> list[dict]:
    """Вложения: загруженные с устройства (data/uploads) или выбранные в проводнике файлы на ПК."""
    if not raw:
        return []
    if not isinstance(raw, list) or len(raw) > 20:
        raise ValueError("Не больше 20 файлов за раз")
    out = []
    for f in raw:
        p = Path(str(f.get("path", "")))
        if not p.is_file() or not _downloadable(p):
            raise ValueError(f"Файл не найден: {p.name or p}")
        out.append({"path": str(p), "name": str(f.get("name") or p.name)[:150], "size": p.stat().st_size})
    return out

async def handle(conn: Conn, data: dict[str, Any]) -> None:
    op = data.get("op")
    sid = data.get("sid")
    if op == "ping":
        conn.queue.put_nowait({"type": "pong"})
        return
    if op == "auth":  # уже авторизован cookie — повторный токен не нужен
        return
    if not isinstance(sid, str) or not sid:
        raise ValueError("Не указана сессия")
    if op == "subscribe":
        await mgr.subscribe(conn, sid, data.get("cwd"))
    elif op == "unsubscribe":
        mgr.unsubscribe(conn, sid)
    elif op == "send":
        text = str(data.get("text", "")).strip()
        images = _images(data.get("images"))
        files = _files(data.get("files"))
        if not text and not images and not files:
            raise ValueError("Пустое сообщение")
        engine = data.get("engine")
        if engine is not None and engine not in ("claude", "codex", "api"):
            raise ValueError("Неизвестный агент")
        raw_mentions = data.get("skillMentions")
        skill_mentions = None
        if isinstance(raw_mentions, list):
            skill_mentions = list(dict.fromkeys(
                name for name in raw_mentions if isinstance(name, str) and re.fullmatch(r"[\w-]+", name)
            ))
        await mgr.send(sid, text, data.get("cwd"), images, files, engine=engine, skill_mentions=skill_mentions)
    elif op == "stop":
        await mgr.stop(sid)
    elif op == "queue_cancel":
        item_id = data.get("id")
        if not isinstance(item_id, str) or not item_id:
            raise ValueError("Не указано сообщение")
        if not mgr.cancel_queued(sid, item_id):
            raise ValueError("Сообщение уже не в очереди")
    elif op == "queue_send_now":
        item_id = data.get("id")
        if not isinstance(item_id, str) or not item_id:
            raise ValueError("Не указано сообщение")
        if not await mgr.send_queued_now(sid, item_id):
            raise ValueError("Сообщение уже не в очереди")
    elif op == "permission":
        choice = data.get("choice")
        if choice not in ("allow", "always", "deny"):
            raise ValueError("Неизвестный ответ")
        if not mgr.resolve(sid, data["token"], choice, data.get("message"), data.get("updated_input")):
            raise ValueError("Запрос разрешения уже неактуален")
    elif op == "prefs":
        await mgr.set_prefs(sid, data.get("model"), data.get("mode"), data.get("effort"), data.get("orchestrator"))
    else:
        raise ValueError(f"Неизвестная операция: {op}")

mount_frontend()


