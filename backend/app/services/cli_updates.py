"""Проверка релизов CLI и обновление той установки, которую запускают чаты OMNEX."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, Callable

from app.accounts import CLI_ENGINES, SYSTEM_DIR, cli_binary, cli_run, run_cli_command, system_account
from app.infrastructure.json_storage import read_json

from .updater import UpdateError

if TYPE_CHECKING:
    from app.runner import Manager

log = logging.getLogger(__name__)
CODEX_TAGS = "https://registry.npmjs.org/-/package/@openai%2Fcodex/dist-tags"
CLAUDE_RELEASES = "https://downloads.claude.ai/claude-code-releases"
VERSION = re.compile(r"[0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8}")


def version_key(version: str) -> tuple[int, ...]:
    # Финальный релиз новее предварительной сборки с тем же номером.
    number, _, prerelease = version.partition("-")
    return (*map(int, number.split(".")), int(not prerelease))


def installed_version(engine: str, configured: str | None) -> str:
    result = cli_run(system_account(engine), "--version", cli_path=configured)
    match = re.search(r"(?<![\d.])(\d+\.\d+\.\d+(?:-[\w.-]+)?)(?![\d.])", result.stdout)
    if result.returncode or not match:
        raise UpdateError("Не удалось определить установленную версию.")
    return match[1]


def latest_version(engine: str) -> str:
    if engine == "claude":
        settings = read_json(SYSTEM_DIR["claude"] / "settings.json", {})
        channel = "stable" if isinstance(settings, dict) and settings.get("autoUpdatesChannel") == "stable" else "latest"
        url = f"{CLAUDE_RELEASES}/{channel}"
    else:
        url = CODEX_TAGS
    request = urllib.request.Request(url, headers={"User-Agent": "omnex-updater"})
    with urllib.request.urlopen(request, timeout=10) as response:
        raw = response.read(64 * 1024)
    latest = json.loads(raw)["latest"] if engine == "codex" else raw.decode().strip()
    if not isinstance(latest, str) or not VERSION.fullmatch(latest):
        raise ValueError("Invalid release version")
    return latest


def check_cli(engine: str, configured: str | None) -> dict:
    status = {"current": None, "latest": None, "available": False, "error": None}
    try:
        try:
            status["current"] = installed_version(engine, configured)
        except ValueError:  # cli_binary не нашёл исполняемый файл
            if configured:
                status["error"] = "Проверьте путь CLAUDE_CLI_PATH в настройках сервера."
            return status
        status["latest"] = latest_version(engine)
        status["available"] = version_key(status["current"]) < version_key(status["latest"])
    except Exception as exc:
        log.warning("Проверка обновлений %s: %s", engine, exc)
        status["error"] = ("Не удалось узнать последнюю версию." if status["current"]
                           else "Не удалось определить установленную версию.")
    return status


def update_command(engine: str, configured: str | None, version: str) -> list[str]:
    binary = cli_binary(engine, configured)
    if engine == "codex":
        # На Windows OMNEX запускает exe внутри глобального npm-пакета, на Unix — ссылку на bin/codex.js.
        # Мастер установки на Unix задаёт собственный --prefix, он может отличаться от npm prefix -g.
        for directory in Path(binary).resolve().parents:
            if directory.parts[-3:] != ("node_modules", "@openai", "codex"):
                continue
            prefix = directory.parents[2]
            if os.name != "nt" and prefix.name == "lib":
                prefix = prefix.parent
            npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
            if not npm:
                raise UpdateError("Для обновления Codex CLI нужен npm.")
            return [npm, "install", "-g", "--prefix", str(prefix), f"@openai/codex@{version}",
                    "--no-audit", "--no-fund", "--ignore-scripts"]
    return [binary, "update"]


def install_cli(engine: str, configured: str | None, version: str) -> str:
    if engine not in CLI_ENGINES or not VERSION.fullmatch(version):
        raise UpdateError("Неизвестный пакет или версия.")
    before = installed_version(engine, configured)
    if version_key(before) >= version_key(version):
        return before  # другой процесс уже обновил CLI
    command = update_command(engine, configured, version)
    try:
        result = run_cli_command(system_account(engine), command, timeout=300)
    except subprocess.TimeoutExpired:
        raise UpdateError("Установка заняла больше 5 минут. Проверьте версию и повторите попытку.") from None
    after = installed_version(engine, configured)
    if version_key(after) < version_key(version):
        log.warning("Установка %s: код %s, версия %s → %s", engine, result.returncode, before, after)
        raise UpdateError(f"После установки активна версия {after}. Проверьте права на обновление и способ установки CLI.")
    return after


class CliUpdates:
    def __init__(self, mgr: Manager, refresh_claude: Callable[[], Awaitable[bool]]):
        self.mgr = mgr
        self.refresh_claude = refresh_claude
        self.paths = {"codex": None, "claude": mgr.cfg.cli_path}
        self.status: dict[str, dict] = {}

    async def check(self) -> None:
        checks = [asyncio.to_thread(check_cli, engine, self.paths[engine]) for engine in CLI_ENGINES]
        self.status = dict(zip(CLI_ENGINES, await asyncio.gather(*checks)))

    async def install(self, engine: str) -> None:
        release = self.status[engine]
        try:
            async with self.mgr.pause_cli(engine):
                version = await asyncio.to_thread(install_cli, engine, self.paths[engine], release["latest"])
        except Exception as exc:
            log.exception("Не удалось обновить %s", engine)
            message = str(exc) if isinstance(exc, (UpdateError, ValueError)) else "Не удалось обновить CLI. Проверьте установку."
            self.status[engine] = {**release, "error": message}
            return

        self.status[engine] = {"current": version, "latest": version, "available": False, "error": None}
        try:
            if engine == "claude":
                if not await asyncio.wait_for(self.refresh_claude(), timeout=30):
                    raise UpdateError("Не удалось получить каталог Claude Code.")
            else:
                accounts = [a for a in self.mgr.accounts.items.values() if a.engine == "codex" and a.kind == "managed"]
                results = await asyncio.gather(*(asyncio.to_thread(cli_run, account, "debug", "models")
                                                 for account in [system_account("codex"), *accounts]), return_exceptions=True)
                if any(isinstance(result, Exception) or result.returncode for result in results):
                    raise UpdateError("Не удалось получить каталог Codex.")
        except Exception:
            log.warning("Не удалось перечитать модели %s", engine, exc_info=True)
            self.status[engine] = {**self.status[engine], "error": "CLI обновлён. Не удалось обновить список моделей."}
        self.mgr.publish_all({"type": "models_changed"})
