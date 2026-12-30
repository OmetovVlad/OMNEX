"""Автоматические названия чатов по первому сообщению пользователя.

Сразу ставится название из текста сообщения (`fallback_title`), а затем фоновая
задача просит модель придумать короткое название: сначала через API-провайдера
(если он настроен), иначе через движок самого чата — Claude SDK или Codex CLI.
Запрос одноразовый, без инструментов и без сохранения сессии. Любая ошибка или
таймаут просто оставляют название из текста.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import signal
import tempfile
import time
import weakref
from contextlib import aclosing, suppress
from typing import TYPE_CHECKING

import claude_agent_sdk as sdk

from .accounts import NO_WINDOW, cli_binary, kill_process
from .integrations.providers import ApiError, complete_text, protocol_for
from .providers import model_list

if TYPE_CHECKING:
    from .runner import Manager

log = logging.getLogger(__name__)

DEFAULT_TITLE = "Новый чат"
MAX_TITLE = 80  # символов в готовом названии
MAX_FALLBACK = 100  # символов в названии из текста сообщения
SNIPPET = 1500  # символов сообщения, которые уходят модели
TIMEOUT = 20.0  # секунд на генерацию названия
CONCURRENCY = 2  # одновременных запросов на названия
ATTEMPTS = 3  # сколько моделей провайдера пробовать, если он не знает выбранную
MAX_TOKENS = 256  # запас на рассуждение reasoning-модели и короткий ответ

SYSTEM = ("Ты придумываешь короткие названия для чатов. Ответь только названием на языке пользователя: "
          "2–5 слов, до 60 символов, без кавычек и точки в конце. Отражай суть задачи, "
          "не пересказывай сообщение дословно.")

LIGHT = frozenset(("haiku", "mini", "flash", "nano", "lite", "small", "instant", "fast", "spark", "cheap"))
REASONING = frozenset(("r1", "reasoner", "reasoning", "thinking", "qwq"))
_WORD = re.compile(r"[a-z0-9]+")
_PREFIX = re.compile(r"^(?:название(?:\s+чата)?|заголовок|тема|title|name)\s*[:—–-]\s*", re.I)
_QUOTES = "«»\"'`“”„"

_semaphores: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = weakref.WeakKeyDictionary()


def fallback_title(text: str, attachments: bool = False) -> str:
    """Название из текста сообщения, пока модель не предложила своё."""
    clean = re.sub(r"\s+", " ", text or "").strip()
    if not clean:
        return "Вложения" if attachments else DEFAULT_TITLE
    return clean[:MAX_FALLBACK].rstrip()


def clean_title(raw: str) -> str | None:
    """Ответ модели → название: без кавычек, префиксов «Название:», точки и лишних строк."""
    if not isinstance(raw, str):
        return None
    lines = [line.strip() for line in raw.replace("\r", "\n").split("\n") if line.strip()]
    if not lines:
        return None
    text = lines[0]
    for _ in range(2):
        text = text.strip(_QUOTES).strip()
        text = _PREFIX.sub("", text).strip()
    text = re.sub(r"\s+", " ", text).strip(_QUOTES).strip()
    text = text.rstrip(" .…,:")
    text = text.strip(_QUOTES).strip()
    if not text or text.casefold() in (DEFAULT_TITLE.casefold(), "без названия", "название"):
        return None
    return text[:MAX_TITLE].rstrip() or None


def build_prompt(text: str, attachments: bool = False, folder: str | None = None) -> str:
    parts = [
        "Придумай название для этого чата.",
        "Ответь только названием на языке пользователя: 2–5 слов, до 60 символов, "
        "без кавычек и точки в конце.",
        "Отражай суть задачи, не пересказывай сообщение дословно.",
    ]
    if folder:
        parts.append("Папка: " + (os.path.basename(folder.rstrip("/\\")) or folder))
    if attachments:
        parts.append("К сообщению приложены файлы или изображения.")
    snippet = re.sub(r"\s+", " ", text or "").strip()[:SNIPPET]
    if snippet:
        parts.append("Сообщение пользователя: " + snippet)
    return "\n\n".join(parts)


def rank_models(models: list[dict]) -> list[str]:
    """Модели от самой подходящей для названия к остальным.

    Лёгкие (haiku/mini/flash/…) впереди, reasoning-модели — в конце; имена вида
    «провайдер/вендор/модель[1m]» с несколькими слэшами или скобками считаются
    менее надёжными, чем обычные «вендор/модель».
    """
    rows: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    for item in models or ():
        if not isinstance(item, dict):
            continue
        value = str(item.get("value") or item.get("id") or "").strip()
        if not value or value == "default" or value in seen:
            continue
        seen.add(value)
        tokens = set(_WORD.findall(f"{value} {item.get('displayName') or ''}".casefold()))
        score = 4 if tokens & LIGHT else 0
        if tokens & REASONING:
            score -= 100
        if value.count("/") > 1 or "[" in value:
            score -= 2
        rows.append((score, -len(rows), value))
    rows.sort(reverse=True)
    return [value for _, _, value in rows]


def pick_model(models: list[dict]) -> str | None:
    ranked = rank_models(models)
    return ranked[0] if ranked else None


def _account_for(mgr, sid: str, engine: str):
    try:
        ids = mgr.account_ids(sid) or {}
        return mgr.accounts.for_engine(engine, ids.get(engine))
    except Exception:
        return None


def api_account(mgr):
    """API-провайдер для названий: по умолчанию, иначе первый готовый."""
    accounts = getattr(mgr, "accounts", None)
    if accounts is None:
        return None
    order = []
    default = (getattr(accounts, "defaults", None) or {}).get("api")
    if default and default in accounts.items:
        order.append(accounts.items[default])
    order += [a for a in accounts.items.values() if a.engine == "api" and a not in order]
    for account in order:
        if not account.base_url or not account.token:
            continue
        if accounts.status(account) != "ok":
            continue
        return account
    return None


def _unknown_model(exc: ApiError) -> bool:
    body = (exc.body or "").lower()
    return exc.status in (400, 404) and ("model" in body or "not found" in body or "does not exist" in body)


async def _api_title(account, prompt: str, timeout: float) -> str:
    models = rank_models(model_list(account))
    if not models:
        raise ValueError(f"У провайдера «{account.name}» нет моделей")
    deadline = time.monotonic() + timeout
    error: ApiError | None = None
    text = ""
    for model in models[:ATTEMPTS]:
        remaining = deadline - time.monotonic()
        if remaining <= 0.5:
            break
        try:
            text = await complete_text(
                protocol_for(model), account.base_url or "", account.token or "", model,
                SYSTEM, prompt, max_tokens=MAX_TOKENS, timeout=remaining)
        except ApiError as exc:
            error = exc
            if _unknown_model(exc):
                continue  # провайдер не знает эту модель — пробуем следующую из списка
            raise
        error = None
        if text.strip():
            return text
    if error is not None:
        raise error
    return text


async def _claude_title(mgr, sid: str, prompt: str, timeout: float) -> str:
    account = _account_for(mgr, sid, "claude")
    if account is None:
        raise ValueError("Не найден аккаунт Claude")
    options = sdk.ClaudeAgentOptions(
        cwd=str(mgr.cfg.data_dir), cli_path=cli_binary("claude", getattr(mgr.cfg, "cli_path", None)),
        model="haiku", effort="low", system_prompt=SYSTEM,
        tools=[], allowed_tools=[], strict_mcp_config=True, setting_sources=[],
        permission_mode="dontAsk", max_turns=1, extra_args={"no-session-persistence": None},
        env=account.sdk_env(), stderr=lambda _: None,
    )

    async def run() -> str:
        text = ""
        async with aclosing(sdk.query(prompt=prompt, options=options)) as messages:
            async for message in messages:
                if isinstance(message, sdk.AssistantMessage):
                    for block in message.content:
                        if isinstance(block, sdk.TextBlock) and block.text.strip():
                            text = block.text
                elif isinstance(message, sdk.ResultMessage):
                    if message.is_error or message.subtype != "success":
                        raise RuntimeError(message.result or message.subtype or "Claude не вернул название")
                    return message.result or text
        return text

    return await asyncio.wait_for(run(), timeout)


def _codex_args(account, cwd: str, model: str | None) -> list[str]:
    args = account.command(
        "exec", "--json", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
        "-C", cwd,
        "-c", 'default_permissions="chat-title"',
        "-c", 'permissions.chat-title.filesystem={":workspace_roots"={"."="read"}}',
        "-c", "permissions.chat-title.network.enabled=false",
        "--disable", "shell_tool", "--disable", "unified_exec", "--disable", "view_image",
        "-c", 'approval_policy="never"', "-c", 'model_reasoning_effort="low"',
        "-c", 'web_search="disabled"', "-c", "mcp_servers={}", "-c", "projects={}",
        "--disable", "apps", "--disable", "hooks", "--disable", "multi_agent", "--disable", "multi_agent_v2",
    )
    if model:
        args += ["-m", model]
    return args + ["-"]


async def _codex_title(mgr, sid: str, prompt: str, timeout: float) -> str:
    from .codex import codex_models

    account = _account_for(mgr, sid, "codex")
    if account is None:
        raise ValueError("Не найден аккаунт Codex")
    model = pick_model(codex_models(account))
    with tempfile.TemporaryDirectory(prefix="omnex-title-") as cwd:
        return await _run_codex(_codex_args(account, cwd, model), account.process_env(), cwd, prompt, timeout)


async def _run_codex(args: list[str], env: dict[str, str], cwd: str, prompt: str, timeout: float) -> str:
    process = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env=env, cwd=cwd,
        creationflags=NO_WINDOW, start_new_session=os.name != "nt", limit=8 * 1024 * 1024)
    stderr = asyncio.create_task(process.stderr.read())

    async def run() -> str:
        process.stdin.write(prompt.encode("utf-8"))
        await process.stdin.drain()
        process.stdin.close()
        text, error, completed = "", "", False
        async for line in process.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type") or ""
            if kind == "item.completed":
                item = event.get("item") or {}
                if item.get("type") == "agent_message":
                    text = item.get("text") or text
            elif kind == "turn.completed":
                completed = True
            elif kind in ("error", "turn.failed"):
                error = (event.get("error") or {}).get("message") or event.get("message") or error
        code = await process.wait()
        if code or not completed:
            detail = (await stderr).decode("utf-8", "replace").strip()
            raise RuntimeError(error or detail or f"Codex завершился без результата (код {code})")
        return text

    try:
        return await asyncio.wait_for(run(), timeout)
    finally:
        if process.returncode is None:
            if os.name == "nt":
                with suppress(OSError):
                    await asyncio.to_thread(kill_process, process.pid)
            else:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
        with suppress(Exception):
            await process.stdout.read()
        with suppress(ProcessLookupError):
            await process.wait()
        await asyncio.gather(stderr, return_exceptions=True)


def _semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _semaphores.get(loop)
    if sem is None:
        sem = _semaphores[loop] = asyncio.Semaphore(CONCURRENCY)
    return sem


async def suggest(mgr, sid: str, engine: str, text: str, *, folder: str | None = None,
                  attachments: bool = False, timeout: float = TIMEOUT) -> str | None:
    """Короткое название по первому сообщению; None — оставить название из текста."""
    prompt = build_prompt(text, attachments, folder)

    async def generate() -> str | None:
        api = _account_for(mgr, sid, "api") if engine == "api" else api_account(mgr)
        if api is not None:
            return await _api_title(api, prompt, timeout)
        if engine == "claude":
            return await _claude_title(mgr, sid, prompt, timeout)
        if engine == "codex":
            return await _codex_title(mgr, sid, prompt, timeout)
        return None

    try:
        async with _semaphore():
            raw = await asyncio.wait_for(generate(), timeout)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # ApiError, OSError, таймаут, ошибка CLI — остаётся название из текста
        log.info("Автоназвание чата %s не получено: %s", sid, exc)
        return None
    return clean_title(raw)
