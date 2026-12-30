"""Process-local components. Only bootstrap and API dependencies need the entire container."""

from dataclasses import dataclass

from . import auth
from .browser import Browser
from .config import Config
from .runner import Manager
from .scenarios.engine import Scenarios
from .services.chat_sync import ChatSync
from .services.mcp import McpService
from .services.preferences import PreferenceService
from .services.storage import Storage
from .services.updater import Updater
from .terminal import TerminalAccess
from .webapp_tasks import WebAppTasks


@dataclass(slots=True)
class Container:
    cfg: Config
    mgr: Manager
    browser: Browser
    jobs: dict[str, WebAppTasks]
    scenarios: Scenarios
    limiter: auth.LoginLimiter
    totp: auth.TotpVerifier | None
    terminal: TerminalAccess
    updater: Updater
    storage: Storage
    preferences: PreferenceService
    mcp: McpService
    chat_sync: ChatSync
