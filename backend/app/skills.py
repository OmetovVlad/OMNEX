"""Свои скиллы Claude Code: создание, правка, удаление.

Личные  — ~/.claude/skills/<имя>/SKILL.md (во всех проектах, в CLI и Desktop);
проекта — <проект>/.claude/skills/<имя>/SKILL.md (только в этом проекте, можно хранить в git).
Папку ~/.claude/skills/synced (скиллы организации из claude.ai) не трогаем.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
USER_DIR = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "skills"
RESERVED = {"synced"}
CODEX_USER_DIR = Path.home() / ".agents" / "skills"
CODEX_LEGACY_DIR = Path.home() / ".codex" / "skills"
API_MENTION = re.compile(r"(?<!\S)/([\w-]+)(?=$|[\s,!?;:]|\.(?![\w./]))")


def _project_dir(cwd: str, engine: str) -> Path:
    return Path(cwd) / (".agents" if engine == "codex" else ".claude") / "skills"


def _cwds(cwd: str | list[str] | tuple[str, ...] | None) -> list[str]:
    """Папки, в которых ищем проектные скиллы: одна папка или все папки проекта."""
    if not cwd:
        return []
    if isinstance(cwd, (list, tuple, set)):
        return [str(c) for c in cwd if c]
    return [str(cwd)]


def _dir(scope: str, cwd: str | None, engine: str = "claude") -> Path:
    if engine not in ("claude", "codex"):
        raise ValueError("Неизвестный агент")
    if scope == "user":
        return CODEX_USER_DIR if engine == "codex" else USER_DIR
    if scope == "project" and cwd:
        return _project_dir(cwd, engine)
    raise ValueError("Не указан проект для скилла проекта")


def _parse(text: str) -> dict:
    text = text.replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    meta: dict[str, str] = {}
    body = text
    if m:
        for line in m.group(1).split("\n"):
            k, sep, v = line.partition(":")
            if sep and not line.startswith((" ", "\t")):
                v = v.strip()
                if len(v) > 1 and v[0] == v[-1] == '"':
                    v = v[1:-1].replace('\\"', '"')
                meta[k.strip()] = v
        body = m.group(2)
    return {"meta": meta, "body": body.lstrip("\n")}


def _render(name: str, description: str, body: str, extra: dict[str, str] | None = None) -> str:
    desc = " ".join(description.split()).replace('"', '\\"')
    lines = ["---", f"name: {name}", f'description: "{desc}"']
    for k, v in (extra or {}).items():
        if k not in ("name", "description") and v:
            lines.append(f"{k}: {v}")
    lines += ["---", "", body.strip(), ""]
    return "\n".join(lines)


def _skill_files(cwd: str | list[str] | tuple[str, ...] | None, engine: str):
    scopes = [("user", _dir("user", None, engine))]
    seen: set[str] = set()
    for folder in _cwds(cwd):
        key = os.path.normcase(os.path.realpath(folder))
        if key in seen:
            continue
        seen.add(key)
        scopes.append(("project", _project_dir(folder, engine)))
    if engine == "codex" and CODEX_LEGACY_DIR != CODEX_USER_DIR:
        scopes.append(("user", CODEX_LEGACY_DIR))
    for scope, root in scopes:
        if not root.is_dir():
            continue
        for d in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            f = d / "SKILL.md"
            if d.name not in RESERVED and f.is_file():
                yield scope, root, f


def list_skills(cwd: str | list[str] | tuple[str, ...] | None, engine: str = "claude") -> list[dict]:
    out = []
    for scope, root, f in _skill_files(cwd, engine):
        try:
            parsed = _parse(f.read_text("utf-8"))
        except (OSError, UnicodeError):
            continue
        meta = parsed["meta"]
        out.append({"scope": scope, "name": f.parent.name, "description": meta.get("description", ""),
                    "body": parsed["body"], "path": str(f), "readOnly": engine == "codex" and root == CODEX_LEGACY_DIR,
                    "extra": {k: v for k, v in meta.items() if k not in ("name", "description")},
                    "files": sorted(p.name for p in f.parent.iterdir() if p.name != "SKILL.md")})
    return out


def api_skills(cwd: str | list[str] | tuple[str, ...] | None, names: list[str] | None = None) -> dict[str, dict]:
    """Resolve local skills by catalog name, with project skills first and Codex first within a scope."""
    projects = [Path(folder).resolve() for folder in _cwds(cwd)]
    requested = set(names) if names is not None else None
    selected = {}
    for engine in ("codex", "claude"):
        for scope, _, file in _skill_files(cwd, engine):
            name = file.parent.name
            if not re.fullmatch(r"[\w-]+", name) or (requested is not None and name not in requested):
                continue
            if name in selected and (scope == "user" or selected[name]["scope"] == "project"):
                continue
            try:
                target = file.resolve(strict=True)
                if target.name != "SKILL.md" or (scope == "project" and not any(target.is_relative_to(p) for p in projects)):
                    continue
                parsed = _parse(target.read_text("utf-8"))
            except (OSError, UnicodeError, RuntimeError):
                continue
            selected[name] = {"engine": engine, "scope": scope, "path": str(file),
                              "description": parsed["meta"].get("description", ""), "body": parsed["body"]}
    return selected


def list_all(project_dirs: list[str], engine: str = "claude") -> dict:
    """Все скиллы для раздела «Скиллы»: личные, по проектам и организации (только чтение)."""
    user = list_skills(None, engine)
    projects = []
    seen: set[str] = set()
    for cwd in project_dirs:
        key = os.path.normcase(os.path.normpath(cwd))
        if key in seen or not _project_dir(cwd, engine).is_dir():
            continue
        seen.add(key)
        items = [s for s in list_skills(cwd, engine) if s["scope"] == "project"]
        if items:
            projects.append({"cwd": cwd, "skills": items})
    org = []
    synced = USER_DIR / "synced"
    if engine == "claude" and synced.is_dir():
        for f in sorted(synced.glob("*/*/SKILL.md"), key=lambda p: p.parent.name.lower()):
            try:
                meta = _parse(f.read_text("utf-8"))["meta"]
            except OSError:
                continue
            org.append({"name": f.parent.name, "description": meta.get("description", ""), "path": str(f)})
    return {"user": user, "projects": projects, "org": org}


def save_skill(scope: str, cwd: str | None, name: str, description: str, body: str,
               original: str | None = None, engine: str = "claude") -> dict:
    name = name.strip().lower()
    if not NAME_RE.match(name) or name in RESERVED:
        raise ValueError("Имя: латиница в нижнем регистре, цифры и дефис, до 63 символов (например, code-review)")
    if not description.strip():
        raise ValueError("Нужно описание: по нему агент решает, когда применить скилл")
    if not body.strip():
        raise ValueError("Пустые инструкции")
    root = _dir(scope, cwd, engine)
    target = root / name
    extra: dict[str, str] = {}
    if original:  # правка: сохраняем доп. поля frontmatter и переименовываем папку при смене имени
        if not NAME_RE.fullmatch(original) or original in RESERVED:
            raise ValueError("Недопустимое исходное имя")
        src = root / original
        if not (src / "SKILL.md").is_file():
            raise KeyError(original)
        extra = {k: v for k, v in _parse((src / "SKILL.md").read_text("utf-8"))["meta"].items()
                 if k not in ("name", "description")}
        if original != name:
            if target.exists():
                raise ValueError(f"Скилл «{name}» уже есть")
            src.rename(target)
    elif target.exists():
        raise ValueError(f"Скилл «{name}» уже есть")
    target.mkdir(parents=True, exist_ok=True)
    (target / "SKILL.md").write_text(_render(name, description, body, extra), "utf-8", newline="\n")
    return {"scope": scope, "name": name, "path": str(target / "SKILL.md")}


def delete_skill(scope: str, cwd: str | None, name: str, engine: str = "claude") -> None:
    if not NAME_RE.match(name) or name in RESERVED:
        raise ValueError("Недопустимое имя")
    target = _dir(scope, cwd, engine) / name
    if not (target / "SKILL.md").is_file():
        raise KeyError(name)
    shutil.rmtree(target)
