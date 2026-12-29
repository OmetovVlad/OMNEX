from __future__ import annotations

import base64
import hashlib
import json
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pydantic import BaseModel, Field

from app.core import exceptions as errors
from app.entities.marketplace import PREVIEW_TYPES, Kind, _check_repo_path, parse_manifest
from app.entities.marketplace import TEMPLATE as TEMPLATE
from app.entities.marketplace import layout_places as layout_places

from . import theme_assets

PAGE_SIZE = 24
MAX_PAGE = 42
MANIFEST_SIZE = 24 * 1024
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
SHA = re.compile(r"[0-9a-f]{40}")
class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


github = build_opener(_NoRedirect())


def _github_json(path: str, params: dict | None = None, limit: int = 1024 * 1024) -> dict:
    query = f"?{urlencode(params)}" if params else ""
    request = Request(f"https://api.github.com{path}{query}", headers={
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2026-03-10",
        "User-Agent": "Omnex-Marketplace",
    })
    try:
        with github.open(request, timeout=8) as response:
            raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("Oversize response")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Expected object")
        return data
    except HTTPError as exc:
        if exc.code == 404:
            raise errors.NotFound("Публичный репозиторий или файл omnex.json не найден.") from exc
        if exc.code in (403, 429):
            raise errors.Unavailable("GitHub ограничил число запросов. Попробуйте позже.") from exc
        raise errors.UpstreamFailure("GitHub не вернул данные каталога.") from exc
    except (OSError, ValueError, RecursionError) as exc:
        raise errors.UpstreamFailure("Не удалось получить данные из GitHub.") from exc


def _valid_repo(repo: str) -> bool:
    return bool(REPO.fullmatch(repo)) and repo.split("/")[1] not in (".", "..")


RAW = "https://raw.githubusercontent.com"
PREVIEW_SIZE = 512 * 1024
REF = re.compile(r"HEAD|[0-9a-f]{40}")


def raw_file(repo: str, path: str, ref: str, limit: int) -> bytes:
    """Файл с raw.githubusercontent.com: не тратит лимит GitHub API (60 запросов в час без токена)."""
    if not _valid_repo(repo) or not REF.fullmatch(ref):
        raise errors.InvalidInput("Неверный репозиторий или коммит.")
    request = Request(f"{RAW}/{quote(repo)}/{ref}/{quote(path)}", headers={"User-Agent": "Omnex-Marketplace"})
    try:
        with github.open(request, timeout=8) as response:
            raw = response.read(limit + 1)
    except HTTPError as exc:
        if exc.code == 404:
            raise errors.NotFound(f"В репозитории нет файла {path}.") from exc
        raise errors.UpstreamFailure("GitHub не вернул файл.") from exc
    except OSError as exc:
        raise errors.UpstreamFailure("Не удалось получить файл из GitHub.") from exc
    if len(raw) > limit:
        raise errors.InvalidContent(f"Файл {path} больше допустимого размера.")
    return raw


def blob_sha(raw: bytes) -> str:
    """Git-хеш файла — то же, что sha файла в GitHub API (revision установленного пакета)."""
    return hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest()


def _summary(repo: str, kind: Kind) -> dict:
    """Манифест для карточки каталога: по revision список понимает, что у пакета есть обновление."""
    try:
        raw = raw_file(repo, "omnex.json", "HEAD", MANIFEST_SIZE)
        manifest = parse_manifest(raw)
    except (errors.AppError, ValueError):
        return {}
    if manifest.type != kind:
        return {}
    return {"revision": blob_sha(raw), "manifest": manifest.model_dump(by_alias=True, exclude_none=True)}


_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="marketplace")


@lru_cache(maxsize=64)
def _catalog(kind: Kind, page: int, _cache_window: int) -> dict:
    result = _github_json("/search/repositories", {
        "q": f"topic:omnex-{kind} is:public archived:false fork:false",
        "sort": "updated", "order": "desc", "per_page": PAGE_SIZE, "page": page,
    })
    rows = result.get("items")
    total = result.get("total_count")
    if not isinstance(rows, list) or type(total) is not int:
        raise errors.UpstreamFailure("GitHub вернул некорректный каталог.")
    items = []
    for row in rows[:PAGE_SIZE]:
        if not isinstance(row, dict) or row.get("private") is not False:
            continue
        repo = row.get("full_name")
        if not isinstance(repo, str) or not _valid_repo(repo):
            continue
        description = row.get("description")
        items.append({"repo": repo, "description": description[:320] if isinstance(description, str) else ""})
    # Манифесты — параллельно и с raw.githubusercontent.com; не прочитался — карточка остаётся с «Подробнее».
    for item, summary in zip(items, _pool.map(lambda item: _summary(item["repo"], kind), items)):
        item.update(summary)
    return {"items": items, "more": page < MAX_PAGE and page * PAGE_SIZE < min(total, 1000)}


def catalog(kind: Kind, page: int = 1) -> dict:
    return _catalog(kind, page, int(time.monotonic() // 300))


def github_raw(repo: str, path: str, ref: str, limit: int) -> bytes:
    """Файл репозитория на конкретном коммите (до 100 МиБ у GitHub, у нас — limit)."""
    request = Request(f"https://api.github.com/repos/{repo}/contents/{quote(path)}?ref={ref}", headers={
        "Accept": "application/vnd.github.raw",
        "X-GitHub-Api-Version": "2026-03-10",
        "User-Agent": "Omnex-Marketplace",
    })
    try:
        with github.open(request, timeout=20) as response:
            raw = response.read(limit + 1)
    except HTTPError as exc:
        if exc.code == 404:
            raise errors.NotFound(f"В репозитории нет файла {path}.") from exc
        if exc.code in (403, 429):
            raise errors.Unavailable("GitHub ограничил число запросов. Попробуйте позже.") from exc
        raise errors.UpstreamFailure("GitHub не вернул файл аддона.") from exc
    except OSError as exc:
        raise errors.UpstreamFailure("Не удалось получить файл из GitHub.") from exc
    if len(raw) > limit:
        raise errors.InvalidContent(f"Файл {path} больше допустимого размера.")
    return raw


def head_commit(repo: str) -> str:
    data = _github_json(f"/repos/{repo}/commits/HEAD", limit=4 * 1024 * 1024)
    sha = data.get("sha")
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise errors.UpstreamFailure("GitHub вернул некорректный коммит.")
    return sha


def read_manifest(repo: str, ref: str | None = None):
    path = f"/repos/{repo}/contents/omnex.json"
    data = _github_json(path, {"ref": ref}, limit=64 * 1024) if ref else _github_json(path, limit=64 * 1024)
    revision, size, content = data.get("sha"), data.get("size"), data.get("content")
    try:
        if (data.get("type") != "file" or data.get("encoding") != "base64"
                or not isinstance(revision, str) or not SHA.fullmatch(revision)
                or type(size) is not int or not 0 < size <= MANIFEST_SIZE or not isinstance(content, str)):
            raise ValueError("Invalid file metadata")
        raw = base64.b64decode(content.replace("\n", ""), validate=True)
        if len(raw) != size:
            raise ValueError("Invalid file size")
        return revision, parse_manifest(raw)
    except ValueError as exc:
        raise errors.InvalidContent("Файл omnex.json не соответствует формату маркетплейса.") from exc


def package(owner: str, name: str, kind: Kind, summary: bool = False) -> dict:
    repo = f"{owner}/{name}"
    if not _valid_repo(repo):
        raise errors.InvalidInput("Неверное имя репозитория GitHub.")
    if summary:
        # Общая проверка не скачивает шрифты, иконки и панели. У v2 могут измениться
        # файлы при прежней версии манифеста, поэтому сравниваем и коммит.
        info = _summary(repo, kind)
        if not info:
            raise errors.UpstreamFailure("Не удалось проверить пакет на GitHub.")
        if info["manifest"].get("schema_version") == 2:
            info["commit"] = head_commit(repo)
        return {"repo": repo, **info}
    revision, manifest = read_manifest(repo)
    if manifest.type != kind:
        raise errors.InvalidContent("Файл omnex.json не соответствует формату маркетплейса.")
    result = {"repo": repo, "revision": revision}
    if manifest.schema_version == 2:
        # Пакет v2 ставится с конкретного коммита: пользователь видит ровно те разрешения и файлы, что будут установлены.
        commit = head_commit(repo)
        revision, manifest = read_manifest(repo, commit)
        if manifest.type != kind:
            raise errors.InvalidContent("Файл omnex.json не соответствует формату маркетплейса.")
        result.update(revision=revision, commit=commit)
        if manifest.type == "theme":
            result["assets"] = theme_assets.prepare(repo, commit, manifest)
    return {**result, "manifest": manifest.model_dump(by_alias=True, exclude_none=True)}


class CommitIn(BaseModel):
    commit: str = Field(pattern=SHA.pattern)


def restore_theme_assets(owner: str, name: str, body: CommitIn) -> dict:
    """Заново скачать файлы установленной темы, если кеш на сервере очистили."""
    repo = f"{owner}/{name}"
    if not _valid_repo(repo):
        raise errors.InvalidInput("Неверное имя репозитория GitHub.")
    _, manifest = read_manifest(repo, body.commit)
    if manifest.type != "theme" or manifest.schema_version != 2:
        raise errors.InvalidContent("У этой темы нет файлов.")
    return theme_assets.prepare(repo, body.commit, manifest)


PREVIEW_MAGIC = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg"}
_previews: OrderedDict[tuple, tuple[bytes, str]] = OrderedDict()
_previews_lock = threading.Lock()


def _image_type(raw: bytes) -> str | None:
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return next((kind for magic, kind in PREVIEW_MAGIC.items() if raw.startswith(magic)), None)


def preview(owner: str, name: str, path: str, ref: str = "HEAD") -> tuple[bytes, str]:
    """Миниатюра темы: только PNG, JPEG и WebP до 512 КиБ, через сервер Omnex — браузер не ходит на GitHub."""
    repo = f"{owner}/{name}"
    try:
        _check_repo_path(path, PREVIEW_TYPES)
    except ValueError:
        raise errors.InvalidInput("Неверный путь к миниатюре.") from None
    # HEAD меняется — держим 5 минут, как каталог; коммит неизменен.
    key = (repo.lower(), path, ref, int(time.monotonic() // 300) if ref == "HEAD" else 0)
    with _previews_lock:
        cached = _previews.get(key)
        if cached:
            _previews.move_to_end(key)
    if not cached:
        raw = raw_file(repo, path, ref, PREVIEW_SIZE)
        kind = _image_type(raw)
        if not kind:
            raise errors.InvalidContent("Миниатюра должна быть картинкой PNG, JPEG или WebP.")
        cached = (raw, kind)
        with _previews_lock:
            _previews[key] = cached
            while len(_previews) > 48:
                _previews.popitem(last=False)
    return cached
