"""MCP Registry discovery and comment-preserving Codex configuration edits."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

import tomlkit
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .accounts import SYSTEM_DIR

CODEX_HOME = SYSTEM_DIR["codex"]
router = APIRouter(prefix="/api/codex/mcp")
_lock = threading.Lock()
RESERVED = ("webapp_browser", "webapp_chat")  # встроенные серверы WebApp
REGISTRY = "https://registry.modelcontextprotocol.io/v0.1/servers"
sync_config = lambda: None


def catalog(search: str = "", cursor: str = "") -> dict:
    params = {"version": "latest", "limit": "30"}
    if search.strip():
        if len(search.strip()) < 3:
            raise HTTPException(400, "Введите минимум 3 символа")
        params["search"] = search.strip()
    if cursor:
        params["cursor"] = cursor
    try:
        request = Request(REGISTRY + "?" + urlencode(params), headers={"User-Agent": "Claude-Web-MCP/1.0"})
        with urlopen(request, timeout=15) as response:
            data = json.load(response)
        servers = [row["server"] for row in data["servers"]
                   if row.get("_meta", {}).get("io.modelcontextprotocol.registry/official", {}).get("status") == "active"]
        return {"servers": servers, "nextCursor": data.get("metadata", {}).get("nextCursor")}
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "Каталог MCP недоступен. Повторите поиск позже.") from None


class ServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    transport: str
    url: str = Field(default="", max_length=4096)
    command: str = Field(default="", max_length=4096)
    args: list[str] = Field(default_factory=list, max_length=200)
    env: dict[str, str] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    bearerTokenEnvVar: str = ""


def validate_name(name: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name in RESERVED:
        raise HTTPException(400, "Имя: латинские буквы, цифры, _ и -. Имена webapp_browser и webapp_chat зарезервированы.")


def server_config(body: ServerIn) -> dict:
    validate_name(body.name)
    if body.transport == "http":
        try:
            url = urlsplit(body.url)
            valid = url.scheme in ("http", "https") and url.hostname and not url.username and not url.password
        except ValueError:
            valid = False
        if not valid or re.search(r"[{}\s]", body.url):
            raise HTTPException(400, "Укажите полный HTTP(S) URL и заполните переменные в адресе")
        if any(not k.strip() or re.search(r"[\r\n]", k + v) for k, v in body.headers.items()):
            raise HTTPException(400, "Некорректный HTTP-заголовок")
        out = {"url": body.url}
        if body.headers:
            out["http_headers"] = body.headers
        if body.bearerTokenEnvVar:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", body.bearerTokenEnvVar):
                raise HTTPException(400, "Некорректное имя переменной токена")
            out["bearer_token_env_var"] = body.bearerTokenEnvVar
        return out
    if body.transport != "stdio" or not body.command.strip() or body.command.startswith("-"):
        raise HTTPException(400, "Укажите команду для stdio или выберите HTTP")
    if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) for key in body.env):
        raise HTTPException(400, "Некорректное имя переменной окружения")
    return {"command": body.command.strip(), "args": body.args, "env": body.env}


def _read():
    sync_config()
    path = CODEX_HOME / "config.toml"
    original = path.read_bytes() if path.exists() else b""
    return path, original, tomlkit.parse(original.decode("utf-8"))


def _write(path, original, doc):
    CODEX_HOME.mkdir(parents=True, exist_ok=True)
    # Another app may have changed the configuration while we were editing it.
    if (path.read_bytes() if path.exists() else b"") != original:
        raise HTTPException(409, "Конфигурация Codex изменилась. Повторите действие.")
    fd, tmp = tempfile.mkstemp(prefix=".mcp-", suffix=".toml", dir=CODEX_HOME)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(tomlkit.dumps(doc))
        os.replace(tmp, path)
        sync_config()
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


@router.get("/catalog")
def search_catalog(q: str = Query(default="", max_length=200), cursor: str = Query(default="", max_length=2000)):
    return catalog(q, cursor)


@router.get("")
def installed():
    try:
        with _lock:
            _, _, doc = _read()
        return [{"name": name, "transport": "http" if "url" in conf else "stdio",
                 "enabled": conf.get("enabled", True)}
                for name, conf in doc.get("mcp_servers", {}).items() if name not in RESERVED]
    except (OSError, ValueError, TypeError, AttributeError):
        raise HTTPException(500, "Не удалось прочитать конфигурацию Codex") from None


@router.post("")
def install(body: ServerIn):
    config = server_config(body)
    try:
        with _lock:
            path, original, doc = _read()
            if "mcp_servers" not in doc:
                doc["mcp_servers"] = tomlkit.table()
            if body.name in doc["mcp_servers"]:
                raise HTTPException(409, "Сервер с таким именем уже настроен. Выберите другое имя.")
            doc["mcp_servers"][body.name] = config
            _write(path, original, doc)
    except (OSError, ValueError, TypeError):
        raise HTTPException(500, "Не удалось сохранить конфигурацию Codex") from None
    return {"ok": True}


@router.delete("/{name}")
def remove(name: str):
    validate_name(name)
    try:
        with _lock:
            path, original, doc = _read()
            if name not in doc.get("mcp_servers", {}):
                raise HTTPException(404, "Сервер не найден в личной конфигурации Codex")
            del doc["mcp_servers"][name]
            _write(path, original, doc)
    except (OSError, ValueError, TypeError):
        raise HTTPException(500, "Не удалось сохранить конфигурацию Codex") from None
    return {"ok": True}
