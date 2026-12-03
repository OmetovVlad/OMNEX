from __future__ import annotations

import base64
import json
import re
import time
from functools import lru_cache
from typing import Annotated, Literal
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

router = APIRouter(prefix="/api/marketplace")
PAGE_SIZE = 24
MAX_PAGE = 42
MANIFEST_SIZE = 24 * 1024
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
SHA = re.compile(r"[0-9a-f]{40}")
Kind = Literal["theme", "addon"]
Color = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]


class ManifestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


def _luminance(color: str) -> float:
    channels = [int(color[offset:offset + 2], 16) / 255 for offset in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return sum(channel * weight for channel, weight in zip(linear, (0.2126, 0.7152, 0.0722)))


def _contrast(first: str, second: str) -> float:
    dark, light = sorted((_luminance(first), _luminance(second)))
    return (light + 0.05) / (dark + 0.05)


class Palette(ManifestModel):
    bg: Color
    side: Color
    surface: Color
    surface2: Color
    line: Color
    fg: Color
    muted: Color
    faint: Color
    accent: Color
    accent_hi: Color = Field(alias="accent-hi")
    on_accent: Color = Field(alias="on-accent")

    @model_validator(mode="after")
    def readable(self):
        backgrounds = (self.bg, self.side, self.surface, self.surface2)
        if (any(_contrast(self.fg, background) < 4.5 or _contrast(self.muted, background) < 4.5
                for background in backgrounds)
                or min(_contrast(self.on_accent, self.accent), _contrast(self.on_accent, self.accent_hi)) < 4.5):
            raise ValueError("Insufficient palette contrast")
        return self


class Manifest(ManifestModel):
    schema_version: Literal[1]
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=320)
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?$", max_length=32)


class Theme(Manifest):
    type: Literal["theme"]
    base: Literal["light", "dark"]
    colors: Palette


class Action(ManifestModel):
    label: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=2000)


class Addon(Manifest):
    type: Literal["addon"]
    actions: list[Action] = Field(min_length=1, max_length=8)


MANIFEST = TypeAdapter(Annotated[Theme | Addon, Field(discriminator="type")])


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
            raise HTTPException(404, "Публичный репозиторий или файл omnex.json не найден.") from exc
        if exc.code in (403, 429):
            raise HTTPException(503, "GitHub ограничил число запросов. Попробуйте позже.") from exc
        raise HTTPException(502, "GitHub не вернул данные каталога.") from exc
    except (OSError, ValueError, RecursionError) as exc:
        raise HTTPException(502, "Не удалось получить данные из GitHub.") from exc


def _valid_repo(repo: str) -> bool:
    return bool(REPO.fullmatch(repo)) and repo.split("/")[1] not in (".", "..")


@lru_cache(maxsize=64)
def _catalog(kind: Kind, page: int, _cache_window: int) -> dict:
    result = _github_json("/search/repositories", {
        "q": f"topic:omnex-{kind} is:public archived:false fork:false",
        "sort": "updated", "order": "desc", "per_page": PAGE_SIZE, "page": page,
    })
    rows = result.get("items")
    total = result.get("total_count")
    if not isinstance(rows, list) or type(total) is not int:
        raise HTTPException(502, "GitHub вернул некорректный каталог.")
    items = []
    for row in rows[:PAGE_SIZE]:
        if not isinstance(row, dict) or row.get("private") is not False:
            continue
        repo = row.get("full_name")
        if not isinstance(repo, str) or not _valid_repo(repo):
            continue
        description = row.get("description")
        items.append({"repo": repo, "description": description[:320] if isinstance(description, str) else ""})
    return {"items": items, "more": page < MAX_PAGE and page * PAGE_SIZE < min(total, 1000)}


@router.get("/catalog")
def catalog(kind: Kind, page: int = Query(default=1, ge=1, le=MAX_PAGE)) -> dict:
    return _catalog(kind, page, int(time.monotonic() // 300))


@router.get("/package/{owner}/{name}")
def package(owner: str, name: str, kind: Kind) -> dict:
    repo = f"{owner}/{name}"
    if not _valid_repo(repo):
        raise HTTPException(400, "Неверное имя репозитория GitHub.")
    data = _github_json(f"/repos/{repo}/contents/omnex.json", limit=64 * 1024)
    revision, size, content = data.get("sha"), data.get("size"), data.get("content")
    try:
        if (data.get("type") != "file" or data.get("encoding") != "base64"
                or not isinstance(revision, str) or not SHA.fullmatch(revision)
                or type(size) is not int or not 0 < size <= MANIFEST_SIZE or not isinstance(content, str)):
            raise ValueError("Invalid file metadata")
        raw = base64.b64decode(content.replace("\n", ""), validate=True)
        if len(raw) != size:
            raise ValueError("Invalid file size")
        manifest = MANIFEST.validate_json(raw)
        if manifest.type != kind:
            raise ValueError("Type does not match the repository topic")
    except ValueError as exc:
        raise HTTPException(422, "Файл omnex.json не соответствует формату маркетплейса.") from exc
    return {"repo": repo, "revision": revision, "manifest": manifest.model_dump(by_alias=True)}
