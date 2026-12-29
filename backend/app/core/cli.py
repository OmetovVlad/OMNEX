"""CLI directories are captured after loading the application environment."""

import os
import re
import shutil
from pathlib import Path

CLI_ENGINES = ("claude", "codex")
ENGINES = (*CLI_ENGINES, "api")  # api — сторонние API-провайдеры (providers.py)
HOME_VAR = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}
DEFAULT_DIR = {e: Path.home() / f".{e}" for e in CLI_ENGINES}
CONFIGURED_DIR = {
    e: Path(value).expanduser().resolve() for e, var in HOME_VAR.items() if (value := os.getenv(var))
}
SYSTEM_DIR = {**DEFAULT_DIR, **CONFIGURED_DIR}
AUTH_VARS = {
    "claude": (
        "CLAUDE_CODE_OAUTH_TOKEN",
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
    ),
    "codex": ("CODEX_API_KEY", "OPENAI_API_KEY", "CODEX_ACCESS_TOKEN", "CODEX_AUTH_JSON"),
}


def cli_binary(engine: str, configured: str | None = None) -> str:
    # У служб (systemd, launchd, Планировщик) PATH урезан — ищем и в типичных местах установки.
    home = Path.home()
    paths = [
        home / ".local" / "bin",
        home / ".claude" / "local",
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        home / ".npm-global" / "bin",
        home / ".volta" / "bin",
        home / ".bun" / "bin",
    ]
    paths += sorted(
        (home / ".nvm" / "versions" / "node").glob("*/bin"),
        reverse=True,
        key=lambda p: tuple(int(n) for n in re.findall(r"\d+", p.parent.name)),
    )
    if os.getenv("APPDATA"):
        paths.append(Path(os.environ["APPDATA"]) / "npm")
    found = shutil.which(configured or engine)
    if not found and not configured:
        found = shutil.which(engine, path=os.pathsep.join(map(str, paths)))
        if found and os.name != "nt":
            # npm-обёртки запускаются через «#!/usr/bin/env node»: node лежит рядом, а в PATH службы его нет.
            os.environ["PATH"] = os.pathsep.join([str(Path(found).parent), os.environ.get("PATH", "")])
    if found and os.name == "nt" and Path(found).suffix.lower() in {".cmd", ".bat"} and not configured:
        vendor = Path(found).parent / "node_modules"
        if engine == "codex":
            vendor = vendor / "@openai" / "codex"
            arch = "aarch64" if os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() == "ARM64" else "x86_64"
            binary = next(vendor.glob(f"**/{arch}-pc-windows-msvc/bin/codex.exe"), None)
        else:
            vendor = vendor / "@anthropic-ai"
            binary = next(vendor.glob("claude-code*/**/claude.exe"), None)
        if binary:
            found = str(binary)
    if not found or (
        os.name == "nt" and engine == "claude" and Path(found).suffix.lower() in {".cmd", ".bat"}
    ):
        raise ValueError(
            f"{'Claude Code' if engine == 'claude' else 'Codex'} CLI не найден. Установите CLI на сервере WebApp."
        )
    return found
