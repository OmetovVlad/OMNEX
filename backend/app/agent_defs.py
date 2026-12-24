"""Определения агентов: субагенты Claude Code и роли субагентов Codex.

Claude — Markdown с YAML-frontmatter, тело файла — системный промпт агента:
  личные  ~/.claude/agents/<имя>.md (папка agents аккаунтов Claude — ссылка на системную);
  проекта <проект>/.claude/agents/<имя>.md.
  Claude Code следит за этими папками и подхватывает правки без перезапуска.

Codex — файл роли TOML, по одному на роль (проверено на codex-cli 0.169):
  личные  $CODEX_HOME/agents/<имя>.toml — пишем в системную ~/.codex/agents, а папки agents
          управляемых аккаунтов Codex делаем ссылкой на неё (как accounts.py делает с skills);
  проекта <проект>/.codex/agents/<имя>.toml — Codex читает их только у доверенного проекта
          (projects.'<путь>'.trust_level = "trusted" в config.toml).
  Обязательны name, description и developer_instructions, иначе Codex молча пропускает роль;
  неизвестный ключ тоже отключает роль. Остальные ключи — слой конфигурации роли
  (model, model_reasoning_effort, sandbox_mode, nickname_candidates, ...).
  Роли, объявленные таблицами [agents.<имя>] в config.toml, показываем только для чтения.

Настройки мультиагентности Codex — секция [agents] в config.toml: enabled,
max_concurrent_threads_per_session (старое имя max_threads), max_depth. Правим системный
config.toml, а на аккаунты его раскладывает sync_config (accounts.sync_files), как в mcp.py.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import tomllib
from pathlib import Path
from typing import Any, Callable

import tomlkit
from tomlkit.exceptions import TOMLKitError

from .accounts import SYSTEM_DIR

CLAUDE_USER_DIR = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "agents"
CODEX_HOME = SYSTEM_DIR["codex"]
# подменяются в main.py: папки управляемых аккаунтов Codex и синхронизация config.toml между ними
codex_homes: Callable[[], list[Path]] = lambda: []
sync_config: Callable[[], None] = lambda: None
_lock = threading.RLock()

NAME_RE = {"claude": re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$"), "codex": re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")}
CLAUDE_FIELDS = ("tools", "disallowedTools", "model", "effort", "permissionMode", "background",
                 "maxTurns", "skills", "memory", "color")
CLAUDE_CHOICES = {
    "effort": ("low", "medium", "high", "xhigh", "max"),
    "permissionMode": ("default", "acceptEdits", "auto", "dontAsk", "bypassPermissions", "plan", "manual"),
    "memory": ("user", "project", "local"),
    "color": ("red", "blue", "green", "yellow", "purple", "orange", "pink", "cyan"),
}
CODEX_FIELDS = ("model", "model_reasoning_effort", "sandbox_mode", "nickname_candidates")
CODEX_CHOICES = {
    "model_reasoning_effort": ("minimal", "low", "medium", "high", "xhigh", "max", "ultra"),
    "sandbox_mode": ("read-only", "workspace-write", "danger-full-access"),
}
CODEX_BUILTIN = (
    ("explorer", "Встроенная роль Codex: быстрые точечные вопросы по коду проекта"),
    ("worker", "Встроенная роль Codex: выполнение части задачи — правки, тесты, исправления"),
)
MODEL_RE = re.compile(r"^[\w.:\[\]/-]{1,100}$")
NICK_RE = re.compile(r"^[A-Za-z0-9 _-]{1,40}$")


def _engine(engine: str) -> str:
    if engine not in ("claude", "codex"):
        raise ValueError("Неизвестный агент")
    return engine


def _user_dir(engine: str) -> Path:
    return CLAUDE_USER_DIR if engine == "claude" else CODEX_HOME / "agents"


def _project_dir(cwd: str, engine: str) -> Path:
    return Path(cwd) / (".claude" if engine == "claude" else ".codex") / "agents"


def _cwds(cwd: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Папки, в которых ищем проектных агентов: одна папка или все папки проекта."""
    if not cwd:
        return []
    if isinstance(cwd, (list, tuple, set)):
        return [str(c) for c in cwd if c]
    return [str(cwd)]


def _dir(scope: str, cwd: str | None, engine: str) -> Path:
    _engine(engine)
    if scope == "user":
        return _user_dir(engine)
    if scope == "project" and cwd:
        return _project_dir(cwd, engine)
    if scope == "project":
        raise ValueError("Не указан проект для агента проекта")
    raise ValueError("Неизвестная область агента")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.stem}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


# ---------- Claude: YAML-frontmatter ----------

_KEY_LINE = re.compile(r"^([A-Za-z_][\w-]*)[ \t]*:(.*)$")


def _split(text: str) -> tuple[list[tuple[str | None, list[str]]], str] | None:
    """Frontmatter → блоки (ключ, исходные строки) с продолжениями; None, если frontmatter нет."""
    text = text.lstrip("﻿").replace("\r\n", "\n")
    m = re.match(r"^---[ \t]*\n(.*?)\n?---[ \t]*(?:\n|$)(.*)$", text, re.S)
    if not m:
        return None
    blocks: list[tuple[str | None, list[str]]] = []
    for line in m.group(1).split("\n"):
        km = _KEY_LINE.match(line)
        if km:
            blocks.append((km.group(1), [line]))
        elif blocks and (not line.strip() or line[:1] in (" ", "\t", "-")):
            blocks[-1][1].append(line)
        else:
            blocks.append((None, [line]))  # комментарий или что-то непонятное — сохраним как есть
    return blocks, m.group(2)


def _unquote(v: str) -> str:
    v = v.strip()
    if len(v) > 1 and v[0] == v[-1] == '"':
        try:
            return json.loads(v)
        except ValueError:
            return v[1:-1].replace('\\"', '"')
    if len(v) > 1 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return v


def _value(lines: list[str]) -> Any:
    """Значение блока frontmatter: строка или список строк (упрощённый YAML)."""
    first = lines[0].split(":", 1)[1].strip()
    rest = lines[1:]
    while rest and not rest[-1].strip():
        rest = rest[:-1]
    if first[:1] in ("|", ">"):
        indent = min((len(x) - len(x.lstrip()) for x in rest if x.strip()), default=0)
        body = [x[indent:] for x in rest]
        return ("\n" if first[0] == "|" else " ").join(body).strip()
    if not first and rest and all(x.strip().startswith("-") or not x.strip() for x in rest):
        return [_unquote(x.strip()[1:]) for x in rest if x.strip()]
    if first.startswith("["):
        inner = " ".join([first, *(x.strip() for x in rest)]).strip()
        inner = inner[1:-1] if inner.endswith("]") else inner[1:]
        return [_unquote(x) for x in inner.split(",") if x.strip()]
    if first[:1] in ('"', "'"):
        return _unquote(" ".join([first, *(x.strip() for x in rest)]))
    first = re.split(r"\s+#", first, maxsplit=1)[0]
    return " ".join([first, *(x.strip() for x in rest)]).strip()


def _scalar(v: str) -> str:
    """Строка YAML: простая, если безопасно, иначе в двойных кавычках (JSON — подмножество YAML)."""
    plain = re.fullmatch(r"[A-Za-z0-9_][\w .,/()*@+=-]*", v) and not v.endswith(" ") and \
        v.lower() not in ("true", "false", "yes", "no", "on", "off", "null", "~") and not re.fullmatch(r"[\d.eE+-]+", v)
    return v if plain else json.dumps(v, ensure_ascii=False)


def _field_out(key: str, value: Any) -> Any:
    if isinstance(value, list):
        value = ", ".join(str(x) for x in value)
    if key == "background":
        return str(value).strip().lower() == "true"
    return str(value)


def _claude_read(path: Path, scope: str) -> dict | None:
    try:
        parsed = _split(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    if parsed is None:
        return None
    blocks, body = parsed
    meta = {k: _value(lines) for k, lines in blocks if k}
    name = meta.get("name")
    if not isinstance(name, str) or not name.strip():
        return None  # без name Claude Code считает файл документацией
    desc = meta.get("description")
    return {"engine": "claude", "scope": scope, "name": name.strip(),
            "description": desc if isinstance(desc, str) else ", ".join(desc or []),
            "prompt": body.lstrip("\n").rstrip() + "\n" if body.strip() else "",
            "path": str(path), "readOnly": False, "error": None,
            "fields": {k: _field_out(k, meta[k]) for k in CLAUDE_FIELDS if k in meta},
            "extra": [k for k, _ in blocks if k and k not in ("name", "description", *CLAUDE_FIELDS)]}


def _claude_list(root: Path, scope: str) -> list[dict]:
    if not root.is_dir():
        return []
    out = [a for f in sorted(root.rglob("*.md"), key=lambda p: str(p).lower()) if (a := _claude_read(f, scope))]
    return out


def _claude_render(name: str, description: str, prompt: str, fields: dict[str, Any],
                   blocks: list[tuple[str | None, list[str]]]) -> str:
    desc = description.strip()
    desc = desc if "\n" in desc else " ".join(desc.split())  # переносы строк (примеры вызова) сохраняем
    lines = ["---", f"name: {name}", f"description: {json.dumps(desc, ensure_ascii=False)}"]
    rendered: dict[str, list[str]] = {}
    for key, value in fields.items():
        if value in (None, "", False, []):
            rendered[key] = []
        elif key == "background":
            rendered[key] = [f"{key}: true"]
        elif key == "skills":
            rendered[key] = [f"{key}:"] + [f"  - {_scalar(x)}" for x in value]
        else:
            rendered[key] = [f"{key}: {_scalar(str(value))}"]
    for key, raw in blocks:
        if key in ("name", "description"):
            continue
        if key in rendered:
            lines += rendered.pop(key)
        else:
            lines += raw
    for key in CLAUDE_FIELDS:
        lines += rendered.pop(key, [])
    lines += ["---", "", prompt.strip(), ""]
    return "\n".join(lines)


def _claude_fields(fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in CLAUDE_FIELDS:
            raise ValueError(f"Неизвестное поле агента: {key}")
        if key == "background":
            out[key] = bool(value) and str(value).lower() != "false"
            continue
        if key == "skills":
            items = value if isinstance(value, list) else str(value or "").split(",")
            items = [str(x).strip() for x in items if str(x).strip()]
            if any(not re.fullmatch(r"[\w:.-]+", x) for x in items):
                raise ValueError("Скиллы: имена через запятую")
            out[key] = items
            continue
        value = " ".join(str(value if value is not None else "").split())
        if not value:
            out[key] = ""
        elif key in CLAUDE_CHOICES and value not in CLAUDE_CHOICES[key]:
            raise ValueError(f"Недопустимое значение {key}: {value}")
        elif key == "model" and not MODEL_RE.match(value):
            raise ValueError("Модель: sonnet, opus, haiku, inherit или полный id модели")
        elif key == "maxTurns" and not (value.isdigit() and 0 < int(value) <= 10000):
            raise ValueError("Максимум ходов — целое число больше нуля")
        else:
            out[key] = value
    return out


# ---------- Codex: файлы ролей TOML ----------

def _codex_read(path: Path, scope: str) -> dict:
    base = {"engine": "codex", "scope": scope, "name": path.stem, "description": "", "prompt": "",
            "path": str(path), "readOnly": False, "error": None, "fields": {}, "extra": [], "source": "file"}
    try:
        data = tomllib.loads(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        return {**base, "error": f"Файл роли не читается: {exc}"}
    fields: dict[str, Any] = {}
    for key in CODEX_FIELDS:
        if key in data:
            v = data[key]
            fields[key] = [str(x) for x in v] if key == "nickname_candidates" and isinstance(v, list) else str(v)
    name = data.get("name")
    out = {**base, "name": str(name or path.stem), "description": str(data.get("description") or ""),
           "prompt": str(data.get("developer_instructions") or ""), "fields": fields,
           "extra": [k for k in data if k not in ("name", "description", "developer_instructions", *CODEX_FIELDS)]}
    missing = [k for k in ("name", "description", "developer_instructions") if not data.get(k)]
    if missing:
        out["error"] = "Codex пропустит роль: нет " + ", ".join(missing)
    return out


def _codex_table_roles(config: Path, scope: str) -> list[dict]:
    """Роли, объявленные в config.toml таблицами [agents.<имя>] — только чтение."""
    try:
        agents = tomllib.loads(config.read_text("utf-8")).get("agents") or {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return []
    return [{"engine": "codex", "scope": scope, "name": name, "description": str(role.get("description") or ""),
             "prompt": "", "path": str(config), "readOnly": True, "error": None, "fields": {}, "extra": [],
             "source": "config"}
            for name, role in agents.items() if isinstance(role, dict)]


def _codex_list(root: Path, scope: str) -> list[dict]:
    files = [_codex_read(f, scope) for f in sorted(root.glob("*.toml"), key=lambda p: p.name.lower())] if root.is_dir() else []
    return files + _codex_table_roles(root.parent / "config.toml", scope)


def trusted(cwd: str) -> bool:
    """Доверен ли проект в системном config.toml Codex (иначе Codex не читает .codex/ проекта)."""
    try:
        projects = tomllib.loads((CODEX_HOME / "config.toml").read_text("utf-8")).get("projects") or {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return False
    levels = {os.path.normcase(os.path.normpath(k)): (v or {}).get("trust_level") for k, v in projects.items()
              if isinstance(v, dict)}
    p = Path(cwd)
    for candidate in (p, *p.parents):
        level = levels.get(os.path.normcase(os.path.normpath(str(candidate))))
        if level:
            return level == "trusted"
    return False


def _codex_render(existing: str | None, name: str, description: str, prompt: str, fields: dict[str, Any]) -> str:
    doc = tomlkit.parse(existing) if existing else tomlkit.document()
    values: dict[str, Any] = {"name": name, "description": " ".join(description.split())}
    values.update(fields)
    for key, value in values.items():
        if value in (None, "", []):
            doc.pop(key, None)
        else:
            doc[key] = value
    text = prompt.strip() + "\n"
    doc["developer_instructions"] = tomlkit.string(text, multiline=True)
    out = tomlkit.dumps(doc)
    try:
        ok = tomllib.loads(out).get("developer_instructions") == text
    except tomllib.TOMLDecodeError:
        ok = False
    if not ok:  # тройные кавычки или особые символы в тексте — обычная строка с экранированием
        doc["developer_instructions"] = text
        out = tomlkit.dumps(doc)
    tomllib.loads(out)  # проверка перед записью
    return out


def _codex_fields(fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in fields.items():
        if key not in CODEX_FIELDS:
            raise ValueError(f"Неизвестное поле роли: {key}")
        if key == "nickname_candidates":
            items = value if isinstance(value, list) else str(value or "").split(",")
            items = [" ".join(str(x).split()) for x in items if str(x).strip()]
            if any(not NICK_RE.match(x) for x in items):
                raise ValueError("Никнеймы: латиница, цифры, пробел, _ и - (кириллицу Codex не принимает)")
            if len({x.lower() for x in items}) != len(items):
                raise ValueError("Никнеймы не должны повторяться")
            out[key] = items
            continue
        value = str(value if value is not None else "").strip()
        if value and key in CODEX_CHOICES and value not in CODEX_CHOICES[key]:
            raise ValueError(f"Недопустимое значение {key}: {value}")
        if value and key == "model" and not MODEL_RE.match(value):
            raise ValueError("Некорректное имя модели")
        out[key] = value
    return out


def link_codex_homes(homes: list[Path] | None = None) -> list[str]:
    """Папка agents управляемых аккаунтов Codex — ссылка на системную ~/.codex/agents."""
    from .accounts import _directory_link, _link_directory

    shared = CODEX_HOME / "agents"
    errors = []
    for home in codex_homes() if homes is None else homes:
        home = Path(home)
        if not home.is_dir() or _directory_link(home) or home == CODEX_HOME:
            continue
        target = home / "agents"
        try:
            if not (_directory_link(target) and target.exists() and target.samefile(shared)):
                _link_directory(target, shared)
        except OSError as exc:
            errors.append(f"{home}: {exc}")
    return errors


# ---------- общее API ----------

def list_defs(cwd: str | list[str] | tuple[str, ...] | None, engine: str = "claude") -> list[dict]:
    """Личные и (если указан cwd или папки проекта) проектные агенты движка."""
    _engine(engine)
    read = _claude_list if engine == "claude" else _codex_list
    out = read(_user_dir(engine), "user")
    seen: set[str] = set()
    for folder in _cwds(cwd):
        key = os.path.normcase(os.path.realpath(folder))
        if key in seen:
            continue
        seen.add(key)
        project = read(_project_dir(folder, engine), "project")
        if engine == "codex":
            ok = trusted(folder)
            for a in project:
                a["trusted"] = ok
        out += project
    return out


def list_all(project_dirs: list[str], engine: str = "claude") -> dict:
    """Все агенты для раздела «Скиллы → Агенты»: личные и по известным проектам."""
    user = list_defs(None, engine)
    projects = []
    seen: set[str] = set()
    for cwd in project_dirs:
        key = os.path.normcase(os.path.normpath(cwd))
        if key in seen:
            continue
        seen.add(key)
        root = _project_dir(cwd, engine)
        if not root.is_dir() and not (engine == "codex" and (root.parent / "config.toml").is_file()):
            continue
        items = [a for a in list_defs(cwd, engine) if a["scope"] == "project"]
        if items:
            projects.append({"cwd": cwd, "agents": items, **({"trusted": trusted(cwd)} if engine == "codex" else {})})
    return {"user": user, "projects": projects}


def _find(root: Path, scope: str, engine: str, name: str) -> dict | None:
    items = _claude_list(root, scope) if engine == "claude" else [
        a for a in _codex_list(root, scope) if a.get("source") == "file"]
    return next((a for a in items if a["name"] == name), None)


def save(engine: str, scope: str, cwd: str | None, name: str, description: str, prompt: str,
         fields: dict[str, Any] | None = None, original: str | None = None) -> dict:
    engine = _engine(engine)
    name = name.strip().lower()
    if not NAME_RE[engine].match(name):
        raise ValueError("Имя: латиница в нижнем регистре, цифры и дефис" + (" или _" if engine == "codex" else "")
                         + ", до 63 символов (например, code-reviewer)")
    if not description.strip():
        raise ValueError("Нужно описание: по нему агент решает, когда поручить работу")
    if not prompt.strip():
        raise ValueError("Пустые инструкции агента")
    fields = (_claude_fields if engine == "claude" else _codex_fields)(fields or {})
    root = _dir(scope, cwd, engine)
    ext = ".md" if engine == "claude" else ".toml"
    with _lock:
        current = _find(root, scope, engine, original) if original else None
        if original and not current:
            raise KeyError(original)
        if (not current or original != name) and _find(root, scope, engine, name):
            raise ValueError(f"Агент «{name}» уже есть")
        if engine == "codex" and name in {a["name"] for a in _codex_table_roles(root.parent / "config.toml", scope)}:
            raise ValueError(f"Роль «{name}» уже объявлена в config.toml")
        old_path = Path(current["path"]) if current else None
        path = old_path if old_path and original == name else root / f"{name}{ext}"
        if path != old_path and path.exists():
            raise ValueError(f"Файл {path.name} уже существует")
        existing = old_path.read_text("utf-8") if old_path else None
        if engine == "claude":
            blocks = (_split(existing) or ([], ""))[0] if existing else []
            text = _claude_render(name, description, prompt, fields, blocks)
            if _split(text) is None:
                raise ValueError("Не удалось собрать frontmatter")
        else:
            try:
                text = _codex_render(existing, name, description, prompt, fields)
            except (tomllib.TOMLDecodeError, TOMLKitError) as exc:
                raise ValueError(f"Файл роли повреждён: {exc}") from None
        _atomic_write(path, text)
        if old_path and old_path != path:
            old_path.unlink(missing_ok=True)
    warnings = link_codex_homes() if engine == "codex" and scope == "user" else []
    return {"engine": engine, "scope": scope, "name": name, "path": str(path), "warnings": warnings}


def delete(engine: str, scope: str, cwd: str | None, name: str) -> None:
    engine = _engine(engine)
    if not name or "/" in name or "\\" in name:
        raise ValueError("Недопустимое имя")
    root = _dir(scope, cwd, engine)
    with _lock:
        current = _find(root, scope, engine, name)
        if not current:
            raise KeyError(name)
        Path(current["path"]).unlink()


def session_roles(cwd: str | list[str] | tuple[str, ...] | None) -> list[dict]:
    """Роли Codex для панели возможностей сессии: свои (проект важнее личных) и встроенные."""
    roles: dict[str, dict] = {}
    for a in list_defs(cwd, "codex"):
        if a.get("error") or (a["scope"] == "project" and not a.get("trusted")):
            continue
        if a["name"] not in roles or a["scope"] == "project":
            roles[a["name"]] = {"name": a["name"], "description": a["description"]}
    for name, desc in CODEX_BUILTIN:
        roles.setdefault(name, {"name": name, "description": desc})
    return list(roles.values())


# ---------- настройки мультиагентности Codex ----------

def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def codex_settings() -> dict:
    sync_config()
    try:
        data = tomllib.loads((CODEX_HOME / "config.toml").read_text("utf-8"))
    except FileNotFoundError:
        data = {}
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"config.toml Codex не читается: {exc}") from None
    agents = data.get("agents") if isinstance(data.get("agents"), dict) else {}
    return {"enabled": agents.get("enabled", True) is not False,
            "max_threads": _int(agents.get("max_concurrent_threads_per_session", agents.get("max_threads"))),
            "max_depth": _int(agents.get("max_depth")),
            "accounts": len([h for h in codex_homes() if Path(h).is_dir()])}


def _apply_settings(text: str, enabled: bool, max_threads: int | None, max_depth: int | None) -> str:
    doc = tomlkit.parse(text)
    if "agents" not in doc:
        doc["agents"] = tomlkit.table()
    agents = doc["agents"]
    values = {"enabled": None if enabled else False, "max_concurrent_threads_per_session": max_threads,
              "max_threads": None, "max_depth": max_depth}
    for key, value in values.items():
        if value is None:
            agents.pop(key, None)
        else:
            agents[key] = value
    if len(agents) == 0:
        del doc["agents"]
    out = tomlkit.dumps(doc)
    check = tomllib.loads(out).get("agents") or {}
    if (check.get("enabled", True) is not False) != enabled or check.get("max_concurrent_threads_per_session") != max_threads \
            or check.get("max_depth") != max_depth or "max_threads" in check:
        raise ValueError("Не удалось аккуратно изменить секцию [agents] в config.toml")
    return out


def save_codex_settings(enabled: bool, max_threads: int | None, max_depth: int | None) -> dict:
    for label, v in (("Максимум субагентов", max_threads), ("Глубина вложенности", max_depth)):
        if v is not None and not (1 <= v <= 64):
            raise ValueError(f"{label}: от 1 до 64 или пусто (по умолчанию Codex)")
    with _lock:
        sync_config()
        path = CODEX_HOME / "config.toml"
        original = path.read_text("utf-8") if path.exists() else ""
        try:
            text = _apply_settings(original, bool(enabled), max_threads, max_depth)
        except (tomllib.TOMLDecodeError, TOMLKitError) as exc:
            raise ValueError(f"config.toml Codex не читается: {exc}") from None
        if text != original:
            _atomic_write(path, text)
        sync_config()  # разложить config.toml по аккаунтам Codex
    return codex_settings()
