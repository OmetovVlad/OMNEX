from __future__ import annotations

import json
import logging

import claude_agent_sdk as sdk

from app.accounts import cli_binary
from app.core.config import Config
from app.runner import Manager

log = logging.getLogger(__name__)

FALLBACK_MODELS = [
    {
        "value": "default",
        "displayName": "По умолчанию",
        "description": "Модель из настроек Claude Code",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
    },
    {
        "value": "opus",
        "displayName": "Opus",
        "description": "",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
    },
    {
        "value": "sonnet",
        "displayName": "Sonnet",
        "description": "",
        "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"],
    },
    {"value": "haiku", "displayName": "Haiku", "description": "", "supportedEffortLevels": []},
]


def cached_models(cfg: Config) -> list[dict]:
    try:
        return json.loads((cfg.data_dir / "models.json").read_text("utf-8")) or FALLBACK_MODELS
    except (OSError, ValueError):
        return FALLBACK_MODELS


async def refresh_models(cfg: Config, mgr: Manager) -> bool:
    """Список моделей берём у самого Claude Code — тот же, что в Desktop (/model)."""
    try:
        account = mgr.accounts.for_engine("claude")
        opts = sdk.ClaudeAgentOptions(
            cwd=str(cfg.data_dir),
            cli_path=cli_binary("claude", cfg.cli_path),
            permission_mode="default",
            env=account.sdk_env(),
            stderr=lambda _: None,
        )
        async with sdk.ClaudeSDKClient(options=opts) as client:
            info = await client.get_server_info() or {}
        models = [
            {
                k: m.get(k)
                for k in (
                    "value",
                    "resolvedModel",
                    "displayName",
                    "description",
                    "supportedEffortLevels",
                    "supportsEffort",
                )
            }
            for m in info.get("models") or []
        ]
        if models:
            (cfg.data_dir / "models.json").write_text(
                json.dumps(models, ensure_ascii=False, indent=1), "utf-8"
            )
            log.info("Модели Claude Code: %s", ", ".join(m["value"] for m in models))
            return True
    except Exception as e:
        log.warning("Не удалось получить список моделей: %s", e)
    return False
