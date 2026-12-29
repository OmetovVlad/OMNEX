import os
import time
from dataclasses import field
from pathlib import Path

from pydantic import ConfigDict
from pydantic.dataclasses import dataclass

from app.core.cli import AUTH_VARS, CONFIGURED_DIR, HOME_VAR, SYSTEM_DIR, cli_binary


@dataclass(frozen=True, config=ConfigDict(extra="forbid", hide_input_in_errors=True))
class Account:
    id: str
    engine: str
    name: str
    kind: str
    email: str | None = None
    dir: str | None = None
    token: str | None = field(default=None, repr=False)
    desktop: tuple[str, ...] = ()
    created: float = field(default_factory=time.time)
    base_url: str | None = None
    models: tuple = ()
    manual_model_ids: tuple[str, ...] = ()
    only_manual_models: bool = False

    @property
    def home(self) -> Path:
        return Path(self.dir) if self.dir else SYSTEM_DIR[self.engine]

    def env(self) -> dict[str, str]:
        env = {"CLAUDE_CODE_OAUTH_TOKEN": self.token} if self.kind == "token" and self.token else {}
        if self.kind == "managed" or (
            self.engine in CONFIGURED_DIR and self.home == CONFIGURED_DIR[self.engine]
        ):
            env[HOME_VAR[self.engine]] = str(self.home)
        return env

    def process_env(self) -> dict[str, str]:
        blocked = (*AUTH_VARS[self.engine], HOME_VAR[self.engine], "CLAUDECODE", "ANTHROPIC_BASE_URL")
        return {
            **{
                k: v
                for k, v in os.environ.items()
                if k.upper() not in blocked and not k.upper().startswith("PROFILE_")
            },
            **self.env(),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }

    def sdk_env(self) -> dict[str, str]:
        # SDK merges options with the parent environment. Empty values clear inherited overrides.
        blocked = (*AUTH_VARS[self.engine], HOME_VAR[self.engine], "ANTHROPIC_BASE_URL")
        return {
            **{k: "" for k in os.environ if k.upper() in blocked or k.upper().startswith("PROFILE_")},
            **self.env(),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }

    def command(self, *args: str, cli_path: str | None = None) -> list[str]:
        command = [cli_binary(self.engine, cli_path)]
        if self.engine == "codex" and self.kind == "managed":
            command += ["-c", 'cli_auth_credentials_store="file"']
        return command + list(args)


def system_account(engine: str) -> Account:
    return Account(
        "c_system" if engine == "claude" else "x_system",
        engine,
        "Claude" if engine == "claude" else "Codex",
        "system",
    )
