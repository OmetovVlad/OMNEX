"""Git для панели инструментов: статус, ветки, история и основные операции с репозиторием.

Все команды выполняются списком аргументов (без оболочки) в корне репозитория, который
обязан лежать в разрешённых папках. Git не должен ничего спрашивать: запросы пароля
отключены, а зависшая команда прерывается по тайм-ауту.
"""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

from app.core import exceptions as errors

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LOCAL_TIMEOUT = 30
PATCH_LIMIT = 512 * 1024
HINTS = (
    (
        (
            "would be overwritten by checkout",
            "would be overwritten by merge",
            "would be overwritten by switch",
        ),
        "Незакоммиченные изменения мешают операции. Закоммитьте их или спрячьте в stash.",
    ),
    (
        ("Not possible to fast-forward", "Diverging branches", "have diverged"),
        "Локальная и удалённая ветки разошлись. Pull без слияния невозможен — нужен merge или rebase.",
    ),
    (("There is no tracking information",), "У ветки нет связанной удалённой ветки."),
    (
        ("fetch first", "non-fast-forward", "[rejected]"),
        "Удалённая ветка ушла вперёд. Сначала заберите изменения (Pull).",
    ),
    (
        (
            "Authentication failed",
            "could not read Username",
            "Permission denied (publickey)",
            "terminal prompts disabled",
        ),
        "Git не смог авторизоваться. Проверьте доступ к удалённому репозиторию на ПК.",
    ),
    (("not fully merged",), "Ветка не слита с текущей. Удалить её можно только принудительно."),
    (("nothing to commit", "no changes added to commit"), "Нет изменений для коммита."),
    (
        ("Please tell me who you are", "unable to auto-detect email"),
        "В git не заданы user.name и user.email.",
    ),
    (("already exists",), "Такое имя уже занято."),
    (
        ("cannot delete branch", "Cannot delete branch"),
        "Нельзя удалить текущую ветку или ветку, открытую в другой рабочей копии.",
    ),
    (
        ("dubious ownership",),
        "Git не доверяет этой папке: она принадлежит другому пользователю Windows (safe.directory).",
    ),
    (
        ("CONFLICT", "unmerged", "needs merge"),
        "Есть конфликт. Разрешите его в файлах и закоммитьте результат.",
    ),
    (
        ("Could not resolve host", "unable to access", "Connection timed out", "Could not read from remote"),
        "Нет связи с удалённым репозиторием.",
    ),
)


def _env() -> dict:
    env = dict(os.environ)
    # Сообщения git — на английском: по ним панель узнаёт типичные ошибки и добавляет пояснение.
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GCM_INTERACTIVE="never",
        GIT_OPTIONAL_LOCKS="0",
        GIT_PAGER="cat",
        PAGER="cat",
        GIT_EDITOR="true",
        LANGUAGE="C",
        LC_MESSAGES="C",
    )
    return env


def explain(message: str) -> str:
    hint = next((text for needles, text in HINTS if any(n in message for n in needles)), None)
    return f"{hint}\n\n{message}" if hint else message


def _command(args) -> list[str]:
    return ["git", "-c", "core.quotepath=false", "-c", "color.ui=never", *args]


def run(
    root: Path, args, *, timeout: float = LOCAL_TIMEOUT, stdin: bytes | None = None, env: dict | None = None
) -> subprocess.CompletedProcess:
    io = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    try:
        return subprocess.run(
            _command(args),
            cwd=root,
            capture_output=True,
            timeout=timeout,
            env={**_env(), **(env or {})},
            creationflags=NO_WINDOW,
            **io,
        )
    except FileNotFoundError:
        raise errors.IntegrationFailure("Git не найден на ПК") from None
    except subprocess.TimeoutExpired:
        raise errors.IntegrationTimeout(
            "Git не ответил вовремя. Возможно, он ждёт пароль или подтверждение на ПК."
        ) from None


def decode_output(data: bytes) -> str:
    return data.decode("utf-8", "replace")


def failure(proc: subprocess.CompletedProcess) -> str:
    text = decode_output(proc.stderr or b"") + "\n" + decode_output(proc.stdout or b"")
    lines = [
        line.rstrip()
        for line in text.splitlines()
        if line.strip() and not line.startswith(("hint:", "warning: in the working copy"))
    ]
    return "\n".join(lines[-15:])[:3000] or f"Git завершился с кодом {proc.returncode}"


def git(root: Path, *args, timeout: float = LOCAL_TIMEOUT, stdin: bytes | None = None) -> str:
    proc = run(root, args, timeout=timeout, stdin=stdin)
    if proc.returncode:
        raise errors.Conflict(explain(failure(proc)))
    return decode_output(proc.stdout)


def succeeds(root: Path, *args) -> bool:
    return run(root, args).returncode == 0


def limited(root: Path, args, limit: int = PATCH_LIMIT) -> tuple[str, bool]:
    """Большой дифф читаем только до предела, чтобы не держать мегабайты в памяти."""
    try:
        proc = subprocess.Popen(
            _command(args),
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            env=_env(),
            creationflags=NO_WINDOW,
        )
    except FileNotFoundError:
        raise errors.IntegrationFailure("Git не найден на ПК") from None
    expired = threading.Event()

    def stop():
        expired.set()
        proc.kill()

    timer = threading.Timer(LOCAL_TIMEOUT, stop)
    timer.start()
    try:
        data = proc.stdout.read(limit + 1)
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
        proc.stdout.close()
        proc.wait()
    if expired.is_set():
        raise errors.IntegrationTimeout("Git не ответил вовремя")
    return decode_output(data[:limit]), len(data) > limit
