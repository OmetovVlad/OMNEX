"""Инструменты агента API-провайдера: файлы, поиск, команды, веб.

Имена и параметры совпадают с инструментами Claude Code, поэтому интерфейс показывает их
теми же карточками (дифф правок, вывод команд). Всё выполняется в отдельном потоке.
"""
from __future__ import annotations

import fnmatch
import html
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from .accounts import NO_WINDOW, kill_process

MAX_OUTPUT = 30_000
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".idea"}

READ_TOOLS = {"Read", "Glob", "Grep", "TodoWrite", "Chats"}
EDIT_TOOLS = {"Write", "Edit"}
EXEC_TOOLS = {"Bash", "PowerShell", "WebFetch"}
TEAM_TOOLS = {"Assign": "assign", "Wait": "wait"}  # имя у модели → действие диспетчера исполнителей


def git_bash() -> str | None:
    if os.name != "nt":
        return shutil.which("bash")
    for candidate in (shutil.which("bash.exe"), r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe"):
        # bash.exe из System32 — это WSL, он не видит пути Windows как ожидается
        if candidate and Path(candidate).is_file() and "system32" not in candidate.lower():
            return candidate
    return None


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def definitions(lead: bool = False, worker: bool = False) -> list[dict]:
    shell_note = "Windows" if os.name == "nt" else "Unix"
    tools = [
        {"name": "Read", "description": "Прочитать текстовый файл (вывод с номерами строк) или список содержимого папки. "
                                         "Путь абсолютный или относительно рабочей папки. Для больших файлов используйте offset/limit.",
         "parameters": _schema({"file_path": {"type": "string", "description": "Путь к файлу или папке"},
                                "offset": {"type": "integer", "description": "Номер первой строки (с 1)"},
                                "limit": {"type": "integer", "description": "Сколько строк прочитать (по умолчанию 2000)"}}, ["file_path"])},
        {"name": "Glob", "description": "Найти файлы по glob-шаблону, например **/*.py или src/**/*.tsx. Возвращает пути, новые сверху.",
         "parameters": _schema({"pattern": {"type": "string"}, "path": {"type": "string", "description": "Папка поиска (по умолчанию рабочая)"}}, ["pattern"])},
        {"name": "Grep", "description": "Поиск по содержимому файлов регулярным выражением (ripgrep).",
         "parameters": _schema({"pattern": {"type": "string", "description": "Регулярное выражение"},
                                "path": {"type": "string", "description": "Файл или папка (по умолчанию рабочая)"},
                                "glob": {"type": "string", "description": "Фильтр файлов, например *.ts"},
                                "case_insensitive": {"type": "boolean"},
                                "output_mode": {"type": "string", "enum": ["files_with_matches", "content", "count"],
                                                "description": "По умолчанию files_with_matches"}}, ["pattern"])},
        {"name": "Write", "description": "Создать или полностью перезаписать файл. Для изменения существующего файла предпочитайте Edit.",
         "parameters": _schema({"file_path": {"type": "string"}, "content": {"type": "string"}}, ["file_path", "content"])},
        {"name": "Edit", "description": "Заменить точный фрагмент в файле. old_string должен встречаться ровно один раз "
                                         "(или укажите replace_all). Сначала прочитайте файл через Read.",
         "parameters": _schema({"file_path": {"type": "string"}, "old_string": {"type": "string"}, "new_string": {"type": "string"},
                                "replace_all": {"type": "boolean"}}, ["file_path", "old_string", "new_string"])},
        {"name": "WebFetch", "description": "Загрузить веб-страницу по URL и вернуть её текст.",
         "parameters": _schema({"url": {"type": "string"}}, ["url"])},
        {"name": "TodoWrite", "description": "План работы для многошаговых задач: передайте весь список целиком при каждом изменении; перед финальным ответом отметьте выполненные пункты completed, а неактуальные уберите.",
         "parameters": _schema({"todos": {"type": "array", "items": _schema({
             "content": {"type": "string"}, "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]},
             "activeForm": {"type": "string"}}, ["content", "status"])}}, ["todos"])},
        {"name": "Chats", "description": "История чатов OMNEX (диалоги пользователя с агентами) по текущему проекту. "
                                          "Диалоги хранятся в OMNEX, а не в папке проекта, поэтому поиск по файлам их не найдёт. "
                                          "action=list ищет чаты проекта по времени последнего изменения (since/until — ISO 8601 по местному "
                                          "времени; дата без времени означает весь день) и необязательной подстроке query; возвращает id, название, "
                                          "время, число сообщений и краткие превью. action=read читает сообщения одного чата по chat_id (только реплики "
                                          "пользователя и ответы ассистента, без размышлений и вызовов инструментов); по умолчанию последние сообщения, "
                                          "offset позволяет прочитать более ранние. Используй, когда просят посмотреть, найти или пересказать диалоги/чаты проекта.",
         "parameters": _schema({"action": {"type": "string", "enum": ["list", "read"], "description": "list — найти чаты проекта; read — прочитать сообщения одного чата"},
                                "since": {"type": "string", "description": "Начало периода, ISO 8601 по местному времени (например 2026-12-25)"},
                                "until": {"type": "string", "description": "Конец периода, ISO 8601 по местному времени"},
                                "query": {"type": "string", "description": "Подстрока для поиска по названию и сообщениям (list)"},
                                "chat_id": {"type": "string", "description": "id чата из action=list (read)"},
                                "limit": {"type": "integer", "description": "Сколько чатов (list) или сообщений (read) вернуть"},
                                "offset": {"type": "integer", "description": "С какого сообщения начать чтение (read, по умолчанию — последние)"}}, [])},
    ]
    if git_bash():
        tools.append({"name": "Bash", "description": f"Выполнить команду в bash ({'Git Bash на ' if os.name == 'nt' else ''}{shell_note}) "
                                                     "в рабочей папке. Для чтения файлов и поиска используйте Read/Glob/Grep.",
                      "parameters": _schema({"command": {"type": "string"}, "description": {"type": "string", "description": "Что делает команда, коротко"},
                                             "timeout": {"type": "integer", "description": "Таймаут в секундах (по умолчанию 120, максимум 600)"}}, ["command"])})
    if os.name == "nt":
        tools.append({"name": "PowerShell", "description": "Выполнить команду Windows PowerShell 5.1 в рабочей папке.",
                      "parameters": _schema({"command": {"type": "string"}, "description": {"type": "string"},
                                             "timeout": {"type": "integer", "description": "Таймаут в секундах (по умолчанию 120, максимум 600)"}}, ["command"])})
    if worker:
        tools = [t for t in tools if t["name"] != "Chats"]  # чужая переписка
    if lead:
        from .team_mcp import TOOLS
        specs = {t["name"]: t for t in TOOLS}
        tools = [t for t in tools if t["name"] not in EDIT_TOOLS]
        tools += [{"name": name, "description": specs[action]["description"], "parameters": specs[action]["inputSchema"]}
                  for name, action in TEAM_TOOLS.items()]
    return tools


class ToolError(Exception):
    pass


def resolve(cwd: str, path: str | None) -> Path:
    if not path:
        return Path(cwd)
    p = Path(os.path.expanduser(path))
    return (p if p.is_absolute() else Path(cwd) / p).resolve()


def inside(cwd: str, path: Path, extra: tuple[str, ...] = ()) -> bool:
    for root in (cwd, *extra):
        try:
            path.resolve().relative_to(Path(root).resolve())
            return True
        except ValueError:
            continue
    return False


def target_path(name: str, args: dict, cwd: str) -> Path | None:
    key = "file_path" if name in ("Read", "Write", "Edit") else "path" if name in ("Glob", "Grep") else None
    return resolve(cwd, args.get(key)) if key else None


def _clip(text: str, limit: int = MAX_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… [вывод обрезан: показано {limit} из {len(text)} символов]"


def _read(cwd: str, args: dict) -> str:
    path = resolve(cwd, args.get("file_path"))
    if path.is_dir():
        entries = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        lines = [f"{e.name}/" if e.is_dir() else f"{e.name}  ({e.stat().st_size} Б)" for e in entries[:500]]
        return f"Папка {path}:\n" + "\n".join(lines) + ("\n…" if len(entries) > 500 else "")
    if not path.is_file():
        raise ToolError(f"Файл не найден: {path}")
    data = path.read_bytes()
    if b"\0" in data[:8000]:
        return f"Двоичный файл ({len(data)} Б), содержимое не показано"
    text = data.decode("utf-8", "replace")
    lines = text.splitlines()
    offset = max(1, int(args.get("offset") or 1))
    limit = max(1, int(args.get("limit") or 2000))
    chunk = lines[offset - 1:offset - 1 + limit]
    out = "\n".join(f"{n:>6}\t{line[:2000]}" for n, line in enumerate(chunk, offset))
    if offset - 1 + limit < len(lines):
        out += f"\n… [ещё {len(lines) - (offset - 1 + limit)} строк, всего {len(lines)}]"
    return out or "(пустой файл)"


def _write(cwd: str, args: dict) -> str:
    path = resolve(cwd, args.get("file_path"))
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(args.get("content") or "")
    return f"{'Файл перезаписан' if existed else 'Файл создан'}: {path}"


def _edit(cwd: str, args: dict) -> str:
    path = resolve(cwd, args.get("file_path"))
    if not path.is_file():
        raise ToolError(f"Файл не найден: {path}")
    old, new = args.get("old_string") or "", args.get("new_string") or ""
    if not old:
        raise ToolError("old_string пустой — для нового файла используйте Write")
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    count = text.count(old)
    if count == 0 and "\r\n" in text and "\r\n" not in old:
        old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        count = text.count(old)
    if count == 0:
        raise ToolError("old_string не найден в файле. Перечитайте файл и укажите точный фрагмент с отступами")
    if count > 1 and not args.get("replace_all"):
        raise ToolError(f"old_string встречается {count} раз(а). Добавьте контекст или укажите replace_all")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(old, new) if args.get("replace_all") else text.replace(old, new, 1))
    return f"Файл изменён: {path} (замен: {count if args.get('replace_all') else 1})"


def _walk(root: Path):
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            yield Path(base) / name


def _glob(cwd: str, args: dict) -> str:
    root = resolve(cwd, args.get("path"))
    pattern = (args.get("pattern") or "").replace("\\", "/")
    if not pattern:
        raise ToolError("Пустой шаблон")
    regex = re.compile(_glob_regex(pattern), re.I if os.name == "nt" else 0)
    found = []
    for path in _walk(root):
        rel = path.relative_to(root).as_posix()
        if regex.fullmatch(rel):
            try:
                found.append((path.stat().st_mtime, path))
            except OSError:
                continue
        if len(found) > 5000:
            break
    found.sort(reverse=True)
    lines = [str(p) for _, p in found[:200]]
    return ("\n".join(lines) + (f"\n… [всего {len(found)}]" if len(found) > 200 else "")) if lines else "Ничего не найдено"


def _glob_regex(pattern: str) -> str:
    """glob → regex: ** — любые папки, * — внутри имени, ?, {a,b}."""
    if "/" not in pattern:
        pattern = "**/" + pattern
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
            continue
        if pattern.startswith("**", i):
            out += ".*"
            i += 2
            continue
        if c == "*":
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c == "{":
            end = pattern.find("}", i)
            if end > i:
                out += "(?:" + "|".join(re.escape(x) for x in pattern[i + 1:end].split(",")) + ")"
                i = end + 1
                continue
            out += re.escape(c)
        else:
            out += re.escape(c)
        i += 1
    return out


def _rg() -> str | None:
    found = shutil.which("rg")
    if found:
        return found
    for p in Path(os.environ.get("LOCALAPPDATA", "")).glob("Microsoft/WinGet/Packages/BurntSushi.ripgrep*/*/rg.exe"):
        return str(p)
    return None


def _grep(cwd: str, args: dict) -> str:
    root = resolve(cwd, args.get("path"))
    pattern = args.get("pattern") or ""
    mode = args.get("output_mode") or "files_with_matches"
    rg = _rg()
    if rg:
        cmd = [rg, "--no-heading", "--color", "never", "--max-columns", "500"]
        if args.get("case_insensitive"):
            cmd.append("-i")
        if args.get("glob"):
            cmd += ["--glob", args["glob"]]
        cmd += {"files_with_matches": ["-l"], "count": ["-c"]}.get(mode, ["-n"])
        cmd += ["--", pattern, str(root)]
        proc = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=NO_WINDOW)
        if proc.returncode not in (0, 1):
            raise ToolError(proc.stderr.decode("utf-8", "replace").strip() or "Ошибка ripgrep")
        out = proc.stdout.decode("utf-8", "replace").strip()
        return _clip(out) if out else "Совпадений нет"
    try:
        regex = re.compile(pattern, re.I if args.get("case_insensitive") else 0)
    except re.error as exc:
        raise ToolError(f"Некорректное выражение: {exc}") from None
    files = [root] if root.is_file() else _walk(root)
    out = []
    for path in files:
        if args.get("glob") and not fnmatch.fnmatch(path.name, args["glob"]):
            continue
        try:
            if path.stat().st_size > 2_000_000:
                continue
            text = path.read_text("utf-8", "ignore")
        except OSError:
            continue
        hits = [(n, line) for n, line in enumerate(text.splitlines(), 1) if regex.search(line)]
        if not hits:
            continue
        if mode == "files_with_matches":
            out.append(str(path))
        elif mode == "count":
            out.append(f"{path}:{len(hits)}")
        else:
            out += [f"{path}:{n}:{line[:500]}" for n, line in hits]
        if len(out) > 2000:
            break
    return _clip("\n".join(out)) if out else "Совпадений нет"


def _shell(name: str, cwd: str, args: dict, cancel: threading.Event) -> tuple[str, bool]:
    command = args.get("command") or ""
    if not command.strip():
        raise ToolError("Пустая команда")
    timeout = min(600, max(1, int(args.get("timeout") or 120)))
    if name == "Bash":
        cmd = [git_bash() or "bash", "-lc", command]
    else:
        cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
               "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command]
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    for key in list(env):
        if key.upper() in ("CLAUDECODE",) or key.upper().startswith("PROFILE_"):
            env.pop(key)
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
    chunks: list[bytes] = []
    reader = threading.Thread(target=lambda: chunks.extend(iter(lambda: proc.stdout.read(4096), b"")), daemon=True)
    reader.start()
    started, reason = time.monotonic(), None
    while proc.poll() is None:
        if cancel.is_set():
            reason = "Остановлено пользователем"
        elif time.monotonic() - started > timeout:
            reason = f"Превышен таймаут {timeout} с"
        if reason:
            kill_process(proc.pid)
            proc.kill()
            break
        time.sleep(0.1)
    proc.wait()
    reader.join(2)
    out = b"".join(chunks).decode("utf-8", "replace").strip()
    code = proc.returncode
    if reason:
        out = (out + "\n" if out else "") + reason
    elif code:
        out = (out + "\n" if out else "") + f"Код выхода: {code}"
    return _clip(out or "(нет вывода)"), bool(reason or code)


def _webfetch(args: dict) -> str:
    url = args.get("url") or ""
    if not url.startswith(("http://", "https://")):
        raise ToolError("URL должен начинаться с http:// или https://")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (claude-web agent)"})
    with urllib.request.urlopen(req, timeout=30) as response:
        raw = response.read(5_000_000)
        charset = response.headers.get_content_charset() or "utf-8"
        kind = response.headers.get("Content-Type") or ""
    text = raw.decode(charset, "replace")
    if "html" in kind or "<html" in text[:1000].lower():
        text = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", text)
        text = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", text)
        text = html.unescape(re.sub(r"<[^>]+>", " ", text))
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return _clip(text, 50_000)


def run(name: str, args: dict, cwd: str, cancel: threading.Event) -> tuple[str, bool]:
    """Выполняет инструмент. Возвращает (текст результата, ошибка ли)."""
    try:
        if name == "Read":
            return _clip(_read(cwd, args)), False
        if name == "Write":
            return _write(cwd, args), False
        if name == "Edit":
            return _edit(cwd, args), False
        if name == "Glob":
            return _glob(cwd, args), False
        if name == "Grep":
            return _grep(cwd, args), False
        if name in ("Bash", "PowerShell"):
            return _shell(name, cwd, args, cancel)
        if name == "WebFetch":
            return _webfetch(args), False
        if name == "TodoWrite":
            return "План обновлён", False
        return f"Неизвестный инструмент: {name}", True
    except ToolError as exc:
        return str(exc), True
    except subprocess.TimeoutExpired:
        return "Превышено время выполнения", True
    except (OSError, ValueError, TypeError) as exc:
        return f"{type(exc).__name__}: {exc}", True
