"""Вопросы и сообщения мастера установки в консоли (без внешних библиотек)."""

from __future__ import annotations

import getpass
import os
import shlex
import subprocess
import sys

# Под pythonw (автозапуск супервизора) консоли нет и sys.stdout равен None: импорт не должен падать.
_TTY = bool(sys.stdout is not None and sys.stdout.isatty())
if os.name == "nt" and _TTY:
    os.system("")  # включает ANSI-цвета в консоли Windows
_COLOR = _TTY and not os.getenv("NO_COLOR")


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def bold(text: str) -> str:
    return _c("1", text)


def dim(text: str) -> str:
    return _c("2", text)


def title(text: str) -> None:
    print("\n" + _c("1;36", "━" * 64) + "\n" + _c("1;36", "  " + text) + "\n" + _c("1;36", "━" * 64))


def step(number: int, total: int, text: str) -> None:
    print("\n" + _c("1;36", f"[{number}/{total}] {text}"))


def info(text: str) -> None:
    print("  " + text)


def ok(text: str) -> None:
    print("  " + _c("32", "✔ ") + text)


def warn(text: str) -> None:
    print("  " + _c("33", "! ") + text)


def error(text: str) -> None:
    print("  " + _c("31", "✖ ") + text)


class Abort(Exception):
    """Пользователь отменил установку."""


def _input(prompt: str) -> str:
    try:
        return input(prompt)
    except EOFError:
        raise Abort("ввод закончился") from None
    except KeyboardInterrupt:
        print()
        raise Abort("прервано") from None


def ask(question: str, default: str | None = None, *, validate=None, allow_empty: bool = False) -> str:
    """Вопрос со значением по умолчанию; validate(value) возвращает текст ошибки или None."""
    hint = f" [{default}]" if default else ""
    while True:
        value = _input(f"  {bold('?')} {question}{dim(hint)}: ").strip()
        if not value and default is not None:
            value = default
        if not value and not allow_empty:
            warn("Нужно ответить.")
            continue
        problem = validate(value) if validate and value else None
        if problem:
            warn(problem)
            continue
        return value


def secret(question: str, *, allow_empty: bool = False) -> str:
    while True:
        if not sys.stdin.isatty():  # ответы из файла/канала: getpass читал бы /dev/tty в обход них
            value = _input(f"  {bold('?')} {question}: ")
            if value or allow_empty:
                return value
            warn("Нужно ответить.")
            continue
        try:
            value = getpass.getpass(f"  {bold('?')} {question}: ")
        except EOFError:
            raise Abort("ввод закончился") from None
        except KeyboardInterrupt:
            print()
            raise Abort("прервано") from None
        if value or allow_empty:
            return value
        warn("Нужно ответить.")


def confirm(question: str, default: bool = True) -> bool:
    hint = "Д/н" if default else "д/Н"
    while True:
        value = _input(f"  {bold('?')} {question} {dim('[' + hint + ']')}: ").strip().lower()
        if not value:
            return default
        if value in ("д", "да", "y", "yes"):
            return True
        if value in ("н", "нет", "n", "no"):
            return False
        warn("Ответьте «д» или «н».")


def choose(question: str, options: list[tuple[str, str, str]], default: str | None = None) -> str:
    """options: (ключ, название, пояснение). Возвращает ключ выбранного варианта."""
    print(f"  {bold('?')} {question}")
    keys = [key for key, _, _ in options]
    for number, (key, label, note) in enumerate(options, 1):
        mark = _c("32", " (по умолчанию)") if key == default else ""
        print(f"     {bold(str(number))}. {label}{mark}")
        if note:
            print(f"        {dim(note)}")
    fallback = str(keys.index(default) + 1) if default in keys else None
    while True:
        value = _input(f"    {dim('номер')}{dim(' [' + fallback + ']') if fallback else ''}: ").strip() or (fallback or "")
        if value.isdigit() and 1 <= int(value) <= len(options):
            return keys[int(value) - 1]
        warn(f"Введите номер от 1 до {len(options)}.")


def run(command: list[str], *, check: bool = True, quiet: bool = False, **kwargs) -> subprocess.CompletedProcess:
    """Запускает команду, показывая её; вывод идёт прямо в консоль, если не quiet."""
    print("  " + dim("$ " + " ".join(shlex.quote(str(part)) for part in command)), flush=True)
    if quiet:
        # Тихие команды ничего не спрашивают; без DEVNULL дочерние процессы (сборка интерфейса)
        # могут съесть ответы мастера, поданные через stdin.
        kwargs.setdefault("stdin", subprocess.DEVNULL)
        kwargs.setdefault("stdout", subprocess.PIPE)
        kwargs.setdefault("stderr", subprocess.STDOUT)
        kwargs.setdefault("text", True)
        kwargs.setdefault("encoding", "utf-8")
        kwargs.setdefault("errors", "replace")
    result = subprocess.run([str(part) for part in command], **kwargs)
    if check and result.returncode != 0:
        if quiet and result.stdout:
            print(result.stdout[-3000:])
        raise RuntimeError(f"Команда завершилась с кодом {result.returncode}: {command[0]}")
    return result
