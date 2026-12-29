import json
import re
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.core import exceptions as errors

REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


github = build_opener(NoRedirect())


def github_json(path: str, params: dict | None = None, limit: int = 1024 * 1024) -> dict:
    query = f"?{urlencode(params)}" if params else ""
    request = Request(
        f"https://api.github.com{path}{query}",
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
            "User-Agent": "Omnex-Marketplace",
        },
    )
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


def valid_repo(repo: str) -> bool:
    return bool(REPO.fullmatch(repo)) and repo.split("/")[1] not in (".", "..")


RAW = "https://raw.githubusercontent.com"

REF = re.compile(r"HEAD|[0-9a-f]{40}")


def raw_file(repo: str, path: str, ref: str, limit: int) -> bytes:
    """Файл с raw.githubusercontent.com: не тратит лимит GitHub API (60 запросов в час без токена)."""
    if not valid_repo(repo) or not REF.fullmatch(ref):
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


def github_raw(repo: str, path: str, ref: str, limit: int) -> bytes:
    """Файл репозитория на конкретном коммите (до 100 МиБ у GitHub, у нас — limit)."""
    request = Request(
        f"https://api.github.com/repos/{repo}/contents/{quote(path)}?ref={ref}",
        headers={
            "Accept": "application/vnd.github.raw",
            "X-GitHub-Api-Version": "2026-03-10",
            "User-Agent": "Omnex-Marketplace",
        },
    )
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
