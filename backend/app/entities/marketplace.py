from __future__ import annotations

import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

Kind = Literal["theme", "addon"]
Color = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]


class ManifestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


def _luminance(color: str) -> float:
    channels = [int(color[offset : offset + 2], 16) / 255 for offset in (1, 3, 5)]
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
    # Фон между «островками» (style.islands). Текста на нём нет, поэтому контраст не проверяется.
    canvas: Color | None = None

    @model_validator(mode="after")
    def readable(self):
        backgrounds = (self.bg, self.side, self.surface, self.surface2)
        if (
            any(
                _contrast(self.fg, background) < 4.5 or _contrast(self.muted, background) < 4.5
                for background in backgrounds
            )
            or min(_contrast(self.on_accent, self.accent), _contrast(self.on_accent, self.accent_hi)) < 4.5
        ):
            raise ValueError("Insufficient palette contrast")
        return self


REPO_PATH = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}){0,7}")


def _check_repo_path(path: str | None, suffix: str | tuple[str, ...] = "") -> None:
    """Путь внутри репозитория: без «..», начальных точек и обратных слешей."""
    if path and (
        not REPO_PATH.fullmatch(path)
        or any(part.strip(".") == "" for part in path.split("/"))
        or not path.lower().endswith(suffix)
    ):
        raise ValueError("Invalid repository path")


PREVIEW_TYPES = (".png", ".jpg", ".jpeg", ".webp")


class Manifest(ManifestModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=320)
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?$", max_length=32)


class Theme(Manifest):
    schema_version: Literal[1]
    type: Literal["theme"]
    base: Literal["light", "dark"]
    colors: Palette
    # Миниатюра для каталога: PNG, JPEG или WebP в репозитории.
    preview: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def preview_path(self):
        _check_repo_path(self.preview, PREVIEW_TYPES)
        return self


# ---------- Тема v2: стиль, шрифты, раскладка и иконки ----------

SLOTS = ("sidebar", "main", "panel", "rail")
AREA_ROW = r"^(?:sidebar|main|panel|rail|\.)(?: (?:sidebar|main|panel|rail|\.)){0,5}$"
FONT_FAMILY = r"^[A-Za-z0-9][A-Za-z0-9 -]{0,39}$"


def layout_places(areas: list[str]) -> dict[str, str]:
    """Где каждая область стоит относительно main: left, right, top или bottom.

    Правила совпадают с frontend/src/lib/theme-layout.ts: все четыре области на месте,
    каждая — прямоугольник и лежит строго с одной стороны от main (не по диагонали).
    """
    grid = [row.split(" ") for row in areas]
    if len({len(row) for row in grid}) != 1:
        raise ValueError("Layout rows must have the same number of cells")
    boxes: dict[str, list[int]] = {}
    for y, row in enumerate(grid):
        for x, name in enumerate(row):
            if name == ".":
                continue
            box = boxes.setdefault(name, [x, y, x, y, 0])
            box[0], box[1], box[2], box[3] = min(box[0], x), min(box[1], y), max(box[2], x), max(box[3], y)
            box[4] += 1
    if set(boxes) != set(SLOTS):
        raise ValueError("Layout must place sidebar, main, panel and rail")
    for x0, y0, x1, y1, count in boxes.values():
        if count != (x1 - x0 + 1) * (y1 - y0 + 1):
            raise ValueError("Layout areas must be rectangles")
    mx0, my0, mx1, my1, _ = boxes["main"]
    places = {}
    for name in ("sidebar", "panel", "rail"):
        x0, y0, x1, y1, _ = boxes[name]
        sides = [
            side
            for side, ok in (("left", x1 < mx0), ("right", x0 > mx1), ("top", y1 < my0), ("bottom", y0 > my1))
            if ok
        ]
        if len(sides) != 1:
            raise ValueError("Each area must lie on exactly one side of main")
        places[name] = sides[0]
    return places


class Islands(ManifestModel):
    """Меню, чат и колонка инструментов — отдельные скруглённые панели с промежутками (от 768 px)."""

    gap: int = Field(default=10, ge=4, le=24)
    radius: int = Field(default=20, ge=0, le=40)
    main: bool = True
    split: bool = False
    glass: bool = False
    outline: bool = True


class Style(ManifestModel):
    radius: float = Field(default=1, ge=0, le=2)
    pills: bool = True
    shadows: Literal["default", "flat"] = "default"
    density: Literal["compact", "default", "comfortable"] = "default"
    islands: Islands | None = None
    glow: list[Color] = Field(default_factory=list, max_length=3)


class Variant(ManifestModel):
    """Палитра (и, если нужно, своё свечение) для режима, который не совпадает с base."""

    colors: Palette
    glow: list[Color] | None = Field(default=None, max_length=3)


class Variants(ManifestModel):
    light: Variant | None = None
    dark: Variant | None = None


class Font(ManifestModel):
    file: str = Field(default="", max_length=200)
    family: list[Annotated[str, Field(pattern=FONT_FAMILY)]] = Field(default_factory=list, max_length=6)
    weight: str = Field(default="400", pattern=r"^[1-9]00(?: [1-9]00)?$")

    @model_validator(mode="after")
    def source(self):
        if not self.file and not self.family:
            raise ValueError("Font needs a file or a family")
        _check_repo_path(self.file, ".woff2")
        return self


class Fonts(ManifestModel):
    sans: Font | None = None
    mono: Font | None = None
    brand: Font | None = None


class Layout(ManifestModel):
    areas: list[Annotated[str, Field(pattern=AREA_ROW)]] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def valid(self):
        layout_places(self.areas)
        return self


class ThemeV2(Manifest):
    """Тема с файлами ставится с конкретного коммита, как аддон v2."""

    schema_version: Literal[2]
    type: Literal["theme"]
    base: Literal["light", "dark"]
    colors: Palette | None = None
    # Палитры для другого режима: тема может быть и светлой, и тёмной. Режим base задают colors.
    variants: Variants | None = None
    style: Style | None = None
    fonts: Fonts | None = None
    layout: Layout | None = None
    icons: str = Field(default="", max_length=200)
    preview: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def complete(self):
        if not (self.colors or self.variants or self.style or self.fonts or self.layout or self.icons):
            raise ValueError("Theme changes nothing")
        if self.variants and getattr(self.variants, self.base) is not None:
            raise ValueError("Palette of the base mode belongs in colors")
        _check_repo_path(self.icons, ".svg")
        _check_repo_path(self.preview, PREVIEW_TYPES)
        return self


class Action(ManifestModel):
    label: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=2000)


class Addon(Manifest):
    schema_version: Literal[1]
    type: Literal["addon"]
    actions: list[Action] = Field(min_length=1, max_length=8)


SETTING_KEY = r"^[a-z][a-z0-9_]{0,31}$"
HTTPS_URL = r"^https://[^\s{}]{1,2040}$"
ORIGIN = r"^https://[a-z0-9.-]{1,253}(?::[0-9]{1,5})?$"
HEADER_NAME = r"^[A-Za-z0-9-]{1,64}$"
TEMPLATE = re.compile(r"\{\{([a-z][a-z0-9_]{0,31})\}\}")


class Setting(ManifestModel):
    key: str = Field(pattern=SETTING_KEY)
    label: str = Field(min_length=1, max_length=60)
    secret: bool = False
    required: bool = False
    placeholder: str = Field(default="", max_length=80)
    help: str = Field(default="", max_length=200)
    link: str = Field(default="", max_length=2048, pattern=r"^(?:https://\S+)?$")


Headers = Annotated[
    dict[Annotated[str, Field(pattern=HEADER_NAME)], Annotated[str, Field(max_length=512)]],
    Field(max_length=4),
]


def _check_headers(headers: dict[str, str]) -> None:
    lowered = [name.lower() for name in headers]
    if len(set(lowered)) != len(lowered) or {"host", "cookie", "content-length"} & set(lowered):
        raise ValueError("Forbidden or duplicate header")
    if any(re.search(r"[\r\n\0]", value) for value in headers.values()):
        raise ValueError("Invalid header value")


class Network(ManifestModel):
    origin: str = Field(pattern=ORIGIN)
    headers: Headers = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid(self):
        _check_headers(self.headers)
        return self


class Mcp(ManifestModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    url: str = Field(pattern=HTTPS_URL)
    headers: Headers = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid(self):
        if self.name.startswith("webapp"):
            raise ValueError("Reserved MCP name")
        _check_headers(self.headers)
        return self


class Panel(ManifestModel):
    title: str = Field(min_length=1, max_length=40)
    entry: str = Field(max_length=200)
    icon: str = Field(default="", max_length=200)
    images: list[Annotated[str, Field(pattern=ORIGIN)]] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def paths(self):
        for path in (self.entry, self.icon):
            _check_repo_path(path)
        return self


class AddonV2(ManifestModel):
    schema_version: Literal[2]
    type: Literal["addon"]
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=320)
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?$", max_length=32)
    actions: list[Action] = Field(default_factory=list, max_length=8)
    settings: list[Setting] = Field(default_factory=list, max_length=8)
    network: list[Network] = Field(default_factory=list, max_length=4)
    mcp: list[Mcp] = Field(default_factory=list, max_length=2)
    panel: Panel | None = None

    @model_validator(mode="after")
    def consistent(self):
        if not (self.panel or self.mcp or self.actions):
            raise ValueError("Addon has nothing to install")
        keys = [setting.key for setting in self.settings]
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate setting key")
        if len({entry.origin for entry in self.network}) != len(self.network) or len(
            {m.name for m in self.mcp}
        ) != len(self.mcp):
            raise ValueError("Duplicate network origin or MCP name")
        for value in (
            *(v for n in self.network for v in n.headers.values()),
            *(v for m in self.mcp for v in m.headers.values()),
        ):
            if any(key not in keys for key in TEMPLATE.findall(value)):
                raise ValueError("Header refers to an unknown setting")
        return self


MANIFEST = TypeAdapter(Annotated[Theme | Addon, Field(discriminator="type")])
MANIFEST_V2 = TypeAdapter(Annotated[ThemeV2 | AddonV2, Field(discriminator="type")])


def parse_manifest(raw: bytes):
    """v1 — палитра или шаблоны; v2 — тема с файлами и раскладкой или аддон с панелью, сетью и MCP."""
    if json.loads(raw).get("schema_version") == 2:
        return MANIFEST_V2.validate_json(raw)
    return MANIFEST.validate_json(raw)


SHA = re.compile(r"[0-9a-f]{40}")


class CommitIn(BaseModel):
    commit: str = Field(pattern=SHA.pattern)
