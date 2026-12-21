"""Аддоны v2: установка с GitHub, настройки и секреты, панель, сетевой прокси и MCP для агентов.

Код аддона выполняется только в браузере, в изолированном iframe. Сервер хранит манифест и файлы
конкретного коммита, подставляет ключи в запросы к объявленным API и подключает MCP к агентам.
"""
from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request as UrlRequest, build_opener

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import marketplace
from .marketplace import SHA, TEMPLATE

router = APIRouter(prefix="/api/addons")
PANEL_SIZE = 4 * 1024 * 1024
ICON_SIZE = 16 * 1024
STORAGE_SIZE = 64 * 1024
REQUEST_SIZE = 1024 * 1024
RESPONSE_SIZE = 8 * 1024 * 1024
# Заголовки, которые панель не может задать сама: их выставляет HTTP-клиент или сервер Omnex.
BLOCKED_HEADERS = {"host", "cookie", "content-length", "connection", "transfer-encoding", "te", "upgrade",
                   "proxy-authorization", "proxy-connection", "keep-alive", "expect", "origin", "referer"}
_lock = threading.RLock()
_root: Path | None = None
# Растёт при каждом изменении аддонов: Codex app-server перезапускается, чтобы подхватить MCP.
generation = 0


def on_change() -> None:
    global generation
    generation += 1


def configure(data_dir: Path) -> None:
    global _root
    _root = data_dir / "addons"
    _root.mkdir(parents=True, exist_ok=True)


def _dir() -> Path:
    if _root is None:
        raise RuntimeError("addons.configure() не вызван")
    return _root


def _slug(repo: str) -> str:
    return repo.lower().replace("/", "__")


def _read(name: str) -> dict:
    try:
        data = json.loads((_dir() / name).read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: bytes, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        if private and os.name != "nt":
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _save(name: str, data: dict, private: bool = False) -> None:
    _write(_dir() / name, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"), private)


def _index() -> dict:
    return _read("index.json")


def _values() -> dict:
    return _read("settings.json")


def _entry(owner: str, name: str) -> dict:
    repo = f"{owner}/{name}"
    entry = _index().get(repo.lower())
    if not entry:
        raise HTTPException(404, "Аддон не установлен")
    return entry


def _configured(manifest: dict, values: dict) -> bool:
    return all(values.get(s["key"]) for s in manifest.get("settings", []) if s.get("required"))


def _render(headers: dict, values: dict) -> dict | None:
    """Подставляет {{key}}; None — не хватает значения."""
    out = {}
    for name, template in headers.items():
        missing = [key for key in TEMPLATE.findall(template) if not values.get(key)]
        if missing:
            return None
        out[name] = TEMPLATE.sub(lambda m: values[m.group(1)], template)
    return out


def _public(entry: dict, values: dict) -> dict:
    manifest = entry["manifest"]
    settings = manifest.get("settings", [])
    return {
        "repo": entry["repo"], "commit": entry["commit"], "revision": entry["revision"], "manifest": manifest,
        "installed": entry.get("installed"), "icon": entry.get("icon") or None,
        "settings": {
            "configured": _configured(manifest, values),
            "values": {s["key"]: values[s["key"]] for s in settings if not s.get("secret") and s["key"] in values},
            "secrets": {s["key"]: bool(values.get(s["key"])) for s in settings if s.get("secret")},
            "mcp": entry.get("mcp", True),
        },
    }


@router.get("")
def installed() -> list[dict]:
    with _lock:
        index, values = _index(), _values()
    return [_public(entry, values.get(key, {})) for key, entry in sorted(index.items(), key=lambda kv: kv[1].get("installed", 0))]


class InstallIn(BaseModel):
    repo: str = Field(max_length=140)
    commit: str = Field(pattern=SHA.pattern)


def _icon(raw: bytes) -> str:
    text = raw.decode("utf-8", "strict").lstrip("﻿").strip()
    if not re.match(r"^(?:<\?xml[^>]*>\s*)?(?:<!--.*?-->\s*)*<svg[\s>]", text, re.S):
        raise HTTPException(422, "Иконка аддона должна быть SVG.")
    return "data:image/svg+xml;base64," + base64.b64encode(text.encode("utf-8")).decode()


@router.post("")
def install(body: InstallIn) -> dict:
    repo = body.repo
    if not marketplace._valid_repo(repo):
        raise HTTPException(400, "Неверное имя репозитория GitHub.")
    revision, manifest = marketplace.read_manifest(repo, body.commit)
    if manifest.type != "addon" or manifest.schema_version != 2:
        raise HTTPException(422, "Это не аддон v2: такие пакеты устанавливаются в браузере.")
    icon = ""
    if manifest.panel:
        html = marketplace.github_raw(repo, manifest.panel.entry, body.commit, PANEL_SIZE)
        try:
            html.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(422, "Панель аддона должна быть HTML в UTF-8.") from None
        _write(_dir() / "assets" / _slug(repo) / body.commit / "panel.html", html)
        if manifest.panel.icon:
            try:
                icon = _icon(marketplace.github_raw(repo, manifest.panel.icon, body.commit, ICON_SIZE))
            except UnicodeDecodeError:
                raise HTTPException(422, "Иконка аддона должна быть SVG в UTF-8.") from None
    key = repo.lower()
    with _lock:
        index = _index()
        previous = index.get(key, {})
        index[key] = {"repo": repo, "commit": body.commit, "revision": revision,
                      "manifest": manifest.model_dump(by_alias=True, exclude_none=True), "icon": icon,
                      "installed": previous.get("installed") or int(time.time() * 1000), "mcp": previous.get("mcp", True)}
        _save("index.json", index)
        # Старые коммиты больше не нужны.
        assets = _dir() / "assets" / _slug(repo)
        for old in assets.iterdir() if assets.exists() else ():
            if old.name != body.commit:
                for file in old.iterdir():
                    file.unlink(missing_ok=True)
                old.rmdir()
        result = _public(index[key], _values().get(key, {}))
    on_change()
    return result


@router.delete("/{owner}/{name}")
def remove(owner: str, name: str) -> dict:
    entry = _entry(owner, name)
    key = entry["repo"].lower()
    with _lock:
        index, values = _index(), _values()
        index.pop(key, None)
        values.pop(key, None)
        _save("index.json", index)
        _save("settings.json", values, private=True)
        assets = _dir() / "assets" / _slug(entry["repo"])
        for folder in assets.iterdir() if assets.exists() else ():
            for file in folder.iterdir():
                file.unlink(missing_ok=True)
            folder.rmdir()
        if assets.exists():
            assets.rmdir()
        (_dir() / "storage" / f"{_slug(entry['repo'])}.json").unlink(missing_ok=True)
    on_change()
    return {"ok": True}


class SettingsIn(BaseModel):
    values: dict[str, str | None] = Field(default_factory=dict)
    mcp: bool | None = None


@router.put("/{owner}/{name}/settings")
def save_settings(owner: str, name: str, body: SettingsIn) -> dict:
    entry = _entry(owner, name)
    key = entry["repo"].lower()
    known = {s["key"] for s in entry["manifest"].get("settings", [])}
    for field, value in body.values.items():
        if field not in known:
            raise HTTPException(400, f"Неизвестная настройка: {field}")
        if value is not None and (len(value) > 4096 or re.search(r"[\r\n\0]", value)):
            raise HTTPException(400, "Значение настройки слишком длинное или содержит перевод строки")
    with _lock:
        values = _values()
        current = values.setdefault(key, {})
        for field, value in body.values.items():
            if value is None or not value.strip():
                current.pop(field, None)
            else:
                current[field] = value.strip()
        _save("settings.json", values, private=True)
        index = _index()
        if body.mcp is not None and key in index:
            index[key]["mcp"] = body.mcp
            _save("index.json", index)
        result = _public(index.get(key, entry), current)
    on_change()
    return result


@router.get("/{owner}/{name}/panel")
def panel(owner: str, name: str) -> dict:
    entry = _entry(owner, name)
    if not entry["manifest"].get("panel"):
        raise HTTPException(404, "У аддона нет панели")
    path = _dir() / "assets" / _slug(entry["repo"]) / entry["commit"] / "panel.html"
    try:
        html = path.read_text("utf-8")
    except OSError:
        raise HTTPException(404, "Файлы панели не найдены. Переустановите аддон.") from None
    images = " ".join(entry["manifest"]["panel"].get("images", []))
    csp = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
           f"img-src data: blob: {images}; font-src data:; media-src data: blob:; "
           "connect-src 'none'; form-action 'none'; base-uri 'none'").replace("  ", " ")
    # Панель показывается через srcdoc (так работает и вход по токену в Telegram), поэтому политика —
    # первым элементом документа: всё содержимое аддона разбирается уже под ней.
    meta = f'<meta http-equiv="Content-Security-Policy" content="{csp}">'
    doctype = re.match(r"\s*<!doctype[^>]*>", html, re.I)
    html = html[:doctype.end()] + meta + html[doctype.end():] if doctype else meta + html
    return {"html": html}


class FetchIn(BaseModel):
    url: str = Field(max_length=8192)
    method: str = Field(default="GET", pattern=r"^(?:GET|POST|PUT|PATCH|DELETE|HEAD)$")
    headers: dict[str, str] = Field(default_factory=dict, max_length=32)
    body: str | None = Field(default=None, max_length=REQUEST_SIZE)
    as_: str = Field(default="text", alias="as", pattern=r"^(?:text|base64)$")


# Без перенаправлений: иначе ключ мог бы уйти на адрес, которого нет в манифесте.
_http = build_opener(marketplace._NoRedirect())


def _origin(url: str) -> str | None:
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
            return None
        port = f":{parts.port}" if parts.port and parts.port != 443 else ""
    except ValueError:
        return None
    return f"https://{parts.hostname.lower()}{port}"


@router.post("/{owner}/{name}/fetch")
def proxy(owner: str, name: str, body: FetchIn) -> dict:
    entry = _entry(owner, name)
    origin = _origin(body.url)
    rule = next((n for n in entry["manifest"].get("network", []) if n["origin"] == origin), None)
    if rule is None or re.search(r"[\s]", body.url):
        raise HTTPException(403, f"Аддону не разрешён доступ к {origin or 'этому адресу'}")
    injected = _render(rule.get("headers", {}), _values().get(entry["repo"].lower(), {}))
    if injected is None:
        raise HTTPException(428, "Аддон не настроен: заполните ключи в настройках")
    headers = {"User-Agent": "Omnex-Addon"}
    for header, value in body.headers.items():
        if (re.fullmatch(r"[A-Za-z0-9-]{1,64}", header) and header.lower() not in BLOCKED_HEADERS
                and not header.lower().startswith(("sec-", "proxy-")) and not re.search(r"[\r\n\0]", value)):
            headers[header] = value
    lowered = {h.lower() for h in injected}
    headers = {h: v for h, v in headers.items() if h.lower() not in lowered} | injected
    request = UrlRequest(body.url, data=body.body.encode("utf-8") if body.body is not None else None,
                         headers=headers, method=body.method)
    try:
        response = _http.open(request, timeout=30)
    except HTTPError as exc:
        response = exc
    except (OSError, ValueError) as exc:
        raise HTTPException(502, f"Сервис {origin} недоступен: {type(exc).__name__}") from exc
    with response:
        raw = response.read(RESPONSE_SIZE + 1) if body.method != "HEAD" else b""
        status = response.status if hasattr(response, "status") else response.code
        out_headers = {k.lower(): v for k, v in response.headers.items() if k.lower() != "set-cookie"}
    if len(raw) > RESPONSE_SIZE:
        raise HTTPException(502, "Ответ сервиса слишком большой")
    text = base64.b64encode(raw).decode() if body.as_ == "base64" else raw.decode("utf-8", "replace")
    return {"status": status, "headers": out_headers, "body": text}


@router.get("/{owner}/{name}/storage")
def get_storage(owner: str, name: str) -> dict:
    entry = _entry(owner, name)
    return _read(f"storage/{_slug(entry['repo'])}.json")


class StorageIn(BaseModel):
    data: dict


@router.put("/{owner}/{name}/storage")
def put_storage(owner: str, name: str, body: StorageIn) -> dict:
    entry = _entry(owner, name)
    raw = json.dumps(body.data, ensure_ascii=False).encode("utf-8")
    if len(raw) > STORAGE_SIZE:
        raise HTTPException(413, "Хранилище аддона ограничено 64 КиБ")
    with _lock:
        _write(_dir() / "storage" / f"{_slug(entry['repo'])}.json", raw)
    return {}


# --- MCP для агентов ---

def mcp_servers() -> list[dict]:
    """HTTP MCP-серверы настроенных аддонов: [{name, url, headers}]. Имена уникальны."""
    if _root is None:
        return []
    with _lock:
        index, values = _index(), _values()
    out, seen = [], set()
    for key, entry in sorted(index.items()):
        if not entry.get("mcp", True) or not _configured(entry["manifest"], values.get(key, {})):
            continue
        for server in entry["manifest"].get("mcp", []):
            headers = _render(server.get("headers", {}), values.get(key, {}))
            if headers is None or server["name"] in seen:
                continue
            seen.add(server["name"])
            out.append({"name": server["name"], "url": server["url"], "headers": headers})
    return out


# Встроенные интеграции с локальным stdio MCP (например, Argus): функции → [{name, command, args}].
local_providers: list = []


def local_servers() -> list[dict]:
    out, seen = [], set()
    for provider in local_providers:
        try:
            servers = provider()
        except Exception:  # noqa: BLE001 — сбой интеграции не должен мешать запуску агента
            continue
        for server in servers:
            if server["name"] not in seen:
                seen.add(server["name"])
                out.append(server)
    return out


def claude_mcp() -> dict:
    # Встроенные интеграции важнее аддонов с тем же именем сервера.
    out = {s["name"]: {"type": "stdio", "command": s["command"], "args": s["args"]} for s in local_servers()}
    for s in mcp_servers():
        out.setdefault(s["name"], {"type": "http", "url": s["url"], "headers": s["headers"]})
    return out


def codex_mcp() -> tuple[list[str], dict[str, str]]:
    """Аргументы -c для Codex и переменные окружения с заголовками: ключи не попадают в командную строку."""
    args, env = [], {}
    local = local_servers()
    for server in local:
        prefix = f"mcp_servers.{server['name']}"
        args += ["-c", f"{prefix}.command={json.dumps(server['command'])}", "-c", f"{prefix}.args={json.dumps(server['args'])}"]
    taken = {server["name"] for server in local}
    for i, server in enumerate(s for s in mcp_servers() if s["name"] not in taken):
        prefix = f"mcp_servers.{server['name']}"
        args += ["-c", f"{prefix}.url={json.dumps(server['url'])}"]
        if server["headers"]:
            names = {}
            for j, (header, value) in enumerate(server["headers"].items()):
                var = f"OMNEX_ADDON_MCP_{i}_{j}"
                env[var] = value
                names[header] = var
            table = "{" + ", ".join(f"{json.dumps(h)} = {json.dumps(v)}" for h, v in names.items()) + "}"
            args += ["-c", f"{prefix}.env_http_headers={table}"]
    return args, env
