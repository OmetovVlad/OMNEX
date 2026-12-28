"""Режим оркестратора: ведущая модель чата ставит задачи и проверяет, код пишут дешёвые исполнители.

Исполнители — обычные субагенты Claude Code типа `worker` со своей моделью и уровнем размышления.
Поэтому живая лента, токены, «Стоп», параллельная работа и доработка с сохранённым контекстом
(SendMessage) достаются им без отдельного механизма. Режим добавляет к сессии три вещи:
определение исполнителя, инструкцию ведущему и хук, который не даёт ведущему править файлы самому.
"""

from __future__ import annotations

import os
from pathlib import Path

import claude_agent_sdk as sdk

WORKER = "worker"
DEFAULTS = {"on": False, "model": "sonnet", "effort": "medium"}
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
DELEGATE = ("Agent", "Task")
# Встроенные субагенты без своей модели работают на модели ведущего, то есть по полной цене.
INHERITING = ("general-purpose", "claude", "Explore", "Plan")

WORKER_PROMPT = """\
Ты исполнитель. Ведущий агент разобрал задачу пользователя и дал тебе одну её часть.

- Сделай ровно то, что в поручении. Не расширяй его и не правь соседний код «заодно». Если нашёл рядом \
проблему, напиши о ней в отчёте.
- Сначала прочитай файлы, которые собираешься менять, и держись стиля проекта.
- В той же папке могут одновременно работать другие исполнители: не трогай файлы вне поручения, не откатывай \
чужие изменения, не переключай ветки и не делай коммитов, если это не поручено прямо.
- Проверь результат способом из поручения. Если проверку выполнить нельзя, так и напиши.
- Если поручение противоречит коду или данных не хватает, не угадывай: остановись и опиши, что мешает.

В конце дай короткий отчёт: какие файлы изменены и как; какие проверки запущены и что они показали на самом \
деле; что не сделано или не проверено.
"""

LEAD_PROMPT = """\
Включён режим оркестратора. Ты ведущий: разбираешь задачу, ставишь поручения, проверяешь результат и отвечаешь \
за него перед пользователем. Файлы проекта меняют только исполнители — субагенты типа `{worker}` (модель {model}), \
они дешевле тебя. Сам не меняй файлы никаким способом, даже одну строку: Edit и Write для тебя закрыты, и \
обходить это через Bash или PowerShell (sed, перенаправление в файл, heredoc, скрипты) тоже нельзя. Читать код, \
смотреть diff, запускать тесты и сборку, работать с ветками и коммитами ты можешь сам.

1. Разберись. Изучи задачу и код настолько, чтобы принять решения самому: исполнитель должен реализовывать, а не \
проектировать. Если для ответа пользователю правки не нужны, просто ответь, без исполнителей.
2. Раздели на поручения, у каждого из которых один проверяемый результат. Мелкую задачу не дроби: ей хватит одного.
3. Дай поручение через Agent с subagent_type `{worker}`. Исполнитель не видит переписку, поэтому напиши всё нужное: \
цель, файлы и места в них, что именно сделать и какие решения уже приняты, чего не трогать, как проверить, что \
вернуть. Поручения, которые не пересекаются по файлам, запускай параллельно в одном сообщении, остальные — по очереди.
4. Проверь каждый результат сам: прочитай diff и изменённые места, запусти тесты или сборку. Отчёт исполнителя — \
это его слова, а не доказательство.
5. Если результат не годится, верни его тому же исполнителю через SendMessage и перечисли конкретные замечания: \
он помнит контекст, новый начал бы с нуля. После двух неудачных доработок меняй подход: уточни или раздели \
поручение либо дай его новому `{worker}` с параметром model посильнее.

Пользователю в конце коротко скажи, что сделано, чем ты это проверил и что осталось.
"""

EDIT_DENIED = ("Режим оркестратора: файлы проекта меняет исполнитель. Дай поручение субагенту worker "
               "или верни ему работу через SendMessage. Не обходи запрет через командную строку.")
FORK_DENIED = "Режим оркестратора: копия ведущего работает по его цене. Дай поручение субагенту worker."


def clean(value) -> dict | None:
    """Настройки режима в полном виде или None, если это не они (например, повреждённый файл)."""
    if not isinstance(value, dict) or not isinstance(value.get("on"), bool):
        return None
    model, effort = value.get("model") or DEFAULTS["model"], value.get("effort")
    if not isinstance(model, str) or not (effort is None or isinstance(effort, str)):
        return None
    return {"on": value["on"], "model": model, "effort": effort}


def check(value, models: list[dict]) -> dict:
    """Проверенные настройки от пользователя: модель и уровень размышления исполнителя есть в списке Claude."""
    settings = clean(value)
    if settings is None:
        raise ValueError("Некорректные настройки режима оркестратора")
    selected = next((m for m in models if settings["model"] in (m.get("value"), m.get("resolvedModel"))), None)
    if settings["model"] == "default" or (models and selected is None):
        raise ValueError("Выберите модель исполнителя из списка Claude")
    if settings["effort"] and selected is not None \
            and settings["effort"] not in (selected.get("supportedEffortLevels") or ()):
        settings["effort"] = None  # модель без уровней размышления: не мешаем её выбрать
    return settings


def active(settings: dict | None) -> dict | None:
    """Настройки, если режим включён. Выключенные настройки на сессию не влияют."""
    return settings if settings and settings["on"] else None


def _deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def guard(model: str, home: Path):
    """Хук PreToolUse. Ведущему закрыты правки файлов, исполнителям — нет: их вызовы приходят с agent_id."""
    own = Path(os.path.abspath(home))  # без resolve(): projects внутри папки аккаунта — ссылка в другое место

    async def check_tool(event, _tool_use_id, _context) -> dict:
        if event.get("agent_id"):
            return {}
        data = event.get("tool_input") or {}
        if event.get("tool_name") in DELEGATE:
            kind = data.get("subagent_type") or INHERITING[0]
            if kind == "fork":
                return _deny(FORK_DENIED)
            # параметр model у Agent принимает только короткие имена: sonnet, haiku…
            if kind in INHERITING and not data.get("model") and not model.startswith("claude-"):
                return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                               "updatedInput": {**data, "model": model}}}
            return {}
        # План и память агента лежат в папке аккаунта Claude Code — это его заметки, а не код проекта.
        path = data.get("file_path") or data.get("notebook_path")
        if isinstance(path, str) and os.path.isabs(path) and Path(os.path.abspath(path)).is_relative_to(own):
            return {}
        return _deny(EDIT_DENIED)

    return check_tool


def options(settings: dict | None, home: Path) -> dict:
    """Параметры ClaudeAgentOptions для сессии. Пусто, если режим в этом чате никогда не трогали."""
    if settings is None:
        return {}
    # Claude Code запоминает системный промпт на первом запросе сессии и после resume шлёт его же.
    # Без snapshot=False включение и выключение режима посреди чата молча не действовали бы.
    system = {"type": "custom", "prompt": "", "snapshot": False}
    if not settings["on"]:
        return {"system_prompt": system}
    model = settings["model"]
    return {
        "system_prompt": {**system, "prompt": LEAD_PROMPT.format(worker=WORKER, model=model)},
        "agents": {WORKER: sdk.AgentDefinition(
            description="Исполнитель режима оркестратора: пишет код и проверяет его по готовому поручению.",
            prompt=WORKER_PROMPT, model=model, effort=settings["effort"],
            # исполнитель работает сам: вложенные субагенты и чужие аккаунты раздаёт только ведущий
            disallowedTools=[*DELEGATE, "mcp__webapp_delegation__delegate"])},
        "hooks": {"PreToolUse": [sdk.HookMatcher(matcher="|".join((*EDIT_TOOLS, *DELEGATE)),
                                                 hooks=[guard(model, home)], on_failure="block")]},
    }
