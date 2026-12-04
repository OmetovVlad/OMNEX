"""Файлы тем v2: шрифты WOFF2 и иконки с конкретного коммита GitHub.

Иконки приходят SVG-спрайтом из <symbol>, а наружу уходят JSON-списком фигур с белым списком
тегов и атрибутов: ни одной строки исходного SVG браузер не получает. Шрифты принимаются только
в WOFF2. Файлы лежат по коммиту и не меняются, поэтому раздаются без входа (шрифты нужны и на
экране входа, и в Telegram, где cookie ненадёжны) и кешируются браузером навсегда. Раздаётся
только то, что уже скачано по запросу вошедшего пользователя: сам этот маршрут в GitHub не ходит.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from . import marketplace

router = APIRouter(prefix="/api/theme-assets")
FONT_SIZE = 2 * 1024 * 1024
ICONS_SIZE = 256 * 1024
MAX_ICONS = 300
MAX_SHAPES = 64
MAX_DEPTH = 6
FONT_SLOTS = ("sans", "mono", "brand")
SVG_NS = "{http://www.w3.org/2000/svg}"
ICON_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
SHAPES = {"path", "circle", "ellipse", "line", "polyline", "polygon", "rect"}
SKIPPED = {"title", "desc", "metadata"}
GEOMETRY = {"d", "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2", "width", "height", "points"}
# Атрибуты оформления наследуются от <g> к фигурам, как в самом SVG.
PAINT = {"fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit",
         "stroke-dasharray", "stroke-dashoffset", "fill-rule", "clip-rule", "opacity", "fill-opacity", "stroke-opacity"}
COLOR = re.compile(r"none|currentColor|#[0-9A-Fa-f]{3,8}")
NUMBERS = re.compile(r"[0-9eE.,+\-\s]{1,20000}")
PATH_DATA = re.compile(r"[MmLlHhVvCcSsQqTtAaZz0-9eE.,+\-\s]{1,20000}")
TRANSFORM = re.compile(r"(?:\s*(?:matrix|translate|scale|rotate|skewX|skewY)\([0-9eE.,+\- ]{1,200}\)\s*,?)+")
KEYWORDS = {"stroke-linecap": {"butt", "round", "square"}, "stroke-linejoin": {"miter", "round", "bevel", "arcs", "miter-clip"},
            "fill-rule": {"nonzero", "evenodd"}, "clip-rule": {"nonzero", "evenodd"}}
_lock = threading.Lock()
_root: Path | None = None


def configure(data_dir: Path) -> None:
    global _root
    _root = data_dir / "theme-assets"
    _root.mkdir(parents=True, exist_ok=True)


def _dir(repo: str, commit: str) -> Path:
    if _root is None:
        raise RuntimeError("theme_assets.configure() не вызван")
    return _root / repo.lower().replace("/", "__") / commit


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ---------- иконки ----------

def _local(tag: str) -> str:
    if tag.startswith(SVG_NS):
        return tag[len(SVG_NS):]
    if tag.startswith("{"):
        raise ValueError("элементы из чужих пространств имён не поддерживаются")
    return tag


def _attributes(element: ET.Element) -> dict[str, str]:
    """Только известные атрибуты; style разбирается на те же атрибуты, остальное отбрасывается."""
    raw: dict[str, str] = {}
    for declaration in element.get("style", "").split(";"):
        key, _, value = declaration.partition(":")
        if key.strip() in PAINT:
            raw[key.strip()] = value.strip()
    for key, value in element.attrib.items():
        if key in GEOMETRY or key in PAINT or key == "transform":
            raw[key] = value.strip()
    clean = {}
    for key, value in raw.items():
        if key in ("fill", "stroke"):
            ok = COLOR.fullmatch(value)
        elif key in KEYWORDS:
            ok = value in KEYWORDS[key]
        elif key == "transform":
            ok = TRANSFORM.fullmatch(value)
        elif key == "d":
            ok = PATH_DATA.fullmatch(value)
        else:
            ok = NUMBERS.fullmatch(value)
        if not ok:
            raise ValueError(f"недопустимое значение {key}")
        clean[key] = value
    return clean


def _shapes(element: ET.Element, inherited: dict[str, str], transform: str, depth: int, out: list) -> None:
    if depth > MAX_DEPTH:
        raise ValueError("слишком глубокая вложенность групп")
    for child in element:
        if not isinstance(child.tag, str):
            continue  # комментарии и инструкции обработки
        tag = _local(child.tag)
        if tag in SKIPPED:
            continue
        attrs = _attributes(child)
        own = attrs.pop("transform", "")
        # Трансформация группы применяется раньше трансформации фигуры — их можно просто записать подряд.
        combined = " ".join(part for part in (transform, own) if part)
        if tag == "g":
            _shapes(child, {**inherited, **{k: v for k, v in attrs.items() if k in PAINT}}, combined, depth + 1, out)
            continue
        if tag not in SHAPES:
            raise ValueError(f"элемент <{tag}> не поддерживается")
        shape = {**inherited, **attrs}
        if combined:
            shape["transform"] = combined
        out.append([tag, shape])
        if len(out) > MAX_SHAPES:
            raise ValueError("слишком много фигур в одной иконке")


def parse_sprite(raw: bytes) -> dict[str, dict]:
    """SVG-спрайт → {id: {"width", "height", "node": [[тег, атрибуты], ...]}}. Ошибка — ValueError."""
    text = raw.decode("utf-8")
    if re.search(r"<!(?:DOCTYPE|ENTITY)", text, re.I):
        raise ValueError("DOCTYPE и сущности не поддерживаются")
    root = ET.fromstring(text)
    if _local(root.tag) != "svg":
        raise ValueError("корневой элемент должен быть <svg>")
    symbols = [child for child in root if isinstance(child.tag, str) and _local(child.tag) == "symbol"]
    for defs in (child for child in root if isinstance(child.tag, str) and _local(child.tag) == "defs"):
        symbols += [child for child in defs if isinstance(child.tag, str) and _local(child.tag) == "symbol"]
    if not symbols:
        raise ValueError("в файле нет ни одного <symbol>")
    if len(symbols) > MAX_ICONS:
        raise ValueError(f"больше {MAX_ICONS} иконок")
    icons: dict[str, dict] = {}
    for symbol in symbols:
        icon_id = symbol.get("id", "")
        if not ICON_ID.fullmatch(icon_id) or icon_id in icons:
            raise ValueError(f"неверный или повторный id «{icon_id[:64]}»")
        box = symbol.get("viewBox", "0 0 24 24").replace(",", " ").split()
        try:
            width, height = float(box[2]), float(box[3])
            if len(box) != 4 or float(box[0]) != 0 or float(box[1]) != 0 or not (0 < width <= 1024 and 0 < height <= 1024):
                raise ValueError
        except (ValueError, IndexError):
            raise ValueError(f"viewBox иконки {icon_id} должен быть вида «0 0 ширина высота»") from None
        node: list = []
        try:
            _shapes(symbol, _attributes(symbol), "", 0, node)
        except ValueError as exc:
            raise ValueError(f"иконка {icon_id}: {exc}") from None
        if not node:
            raise ValueError(f"иконка {icon_id} пустая")
        icons[icon_id] = {"width": width, "height": height, "node": node}
    return icons


# ---------- подготовка ----------

def prepare(repo: str, commit: str, manifest) -> dict:
    """Скачать и проверить файлы темы на коммите. Повторно — из кеша, без GitHub."""
    folder = _dir(repo, commit)
    with _lock:
        try:
            return json.loads((folder / "meta.json").read_text("utf-8"))
        except (OSError, ValueError):
            pass
        icons: dict = {}
        if manifest.icons:
            raw = marketplace.github_raw(repo, manifest.icons, commit, ICONS_SIZE)
            try:
                icons = parse_sprite(raw)
            except (ValueError, ET.ParseError, UnicodeDecodeError) as exc:
                raise HTTPException(422, f"Иконки темы не прошли проверку: {exc}") from None
        fonts = []
        for slot in FONT_SLOTS:
            font = getattr(manifest.fonts, slot, None) if manifest.fonts else None
            if not font or not font.file:
                continue
            raw = marketplace.github_raw(repo, font.file, commit, FONT_SIZE)
            if raw[:4] != b"wOF2":
                raise HTTPException(422, f"Шрифт {font.file} должен быть в формате WOFF2.")
            _write(folder / f"{slot}.woff2", raw)
            fonts.append(slot)
        meta = {"icons": icons, "fonts": fonts}
        # meta.json пишется последним: по нему видно, что все файлы коммита на месте.
        _write(folder / "meta.json", json.dumps(meta, separators=(",", ":")).encode("utf-8"))
        return meta


@router.get("/{owner}/{name}/{commit}/{file}")
def font(owner: str, name: str, commit: str, file: str) -> FileResponse:
    repo = f"{owner}/{name}"
    slot = file.removesuffix(".woff2")
    if not marketplace._valid_repo(repo) or not marketplace.SHA.fullmatch(commit) or not file.endswith(".woff2") or slot not in FONT_SLOTS:
        raise HTTPException(404, "Файл не найден")
    path = _dir(repo, commit) / file
    if not path.is_file():
        raise HTTPException(404, "Файл не найден")
    return FileResponse(path, media_type="font/woff2", headers={
        "Cache-Control": "public, max-age=31536000, immutable",
        "Content-Security-Policy": "default-src 'none'",
        "Cross-Origin-Resource-Policy": "same-origin",
    })
