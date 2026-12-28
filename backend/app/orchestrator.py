"""Режим оркестратора: ведущая модель чата ставит задачи и проверяет, код пишут дешёвые исполнители.

Пара «ведущий Claude, исполнитель Claude на том же аккаунте» (родная, native) работает на встроенных
субагентах Claude Code типа `worker` со своей моделью и уровнем размышления: живая лента, токены, «Стоп»,
параллельная работа и доработка с сохранённым контекстом (SendMessage) достаются им без отдельного
механизма. Остальным парам движков исполнителей запускает OMNEX (team.py, инструменты assign и wait).
Здесь — настройки, инструкции ведущему и исполнителю и параметры сессии Claude, включая хук, который
не даёт ведущему править файлы самому.
"""

from __future__ import annotations

import os
from pathlib import Path

import claude_agent_sdk as sdk

WORKER = "worker"
ENGINES = ("claude", "codex", "api")
# engine, account, model и effort описывают исполнителя. account None — аккаунт чата, если движок
# совпадает, иначе аккаунт движка по умолчанию.
DEFAULTS = {"on": False, "engine": "claude", "account": None, "model": "sonnet", "effort": "medium"}
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
DELEGATE = ("Agent", "Task")
# Встроенные субагенты без своей модели работают на модели ведущего, то есть по полной цене.
INHERITING = ("general-purpose", "claude", "Explore", "Plan")

WORKER_PROMPT = """\
Ты исполнитель. Ведущий агент разобрал задачу пользователя и дал тебе одну её часть.

- Сделай ровно то, что в поручении. Не расширяй его и не правь соседний код «заодно». Если нашёл рядом \
проблему, напиши о ней в отчёте.
- Сначала прочитай файлы, которые собираешься менять, и держись стиля проекта.
- Меняй файлы инструментом правки (Edit, Write, apply_patch), а не записью из командной строки: она портит \
кодировку и окончания строк.
- В той же папке могут одновременно работать другие исполнители: не трогай файлы вне поручения, не откатывай \
чужие изменения, не переключай ветки и не делай коммитов, если это не поручено прямо.
- Проверь результат способом из поручения. Если проверку выполнить нельзя, так и напиши.
- Если поручение противоречит коду или данных не хватает, не угадывай: остановись и опиши, что мешает.

В конце дай короткий отчёт: какие файлы изменены и как; какие проверки запущены и что они показали на самом \
деле; что не сделано или не проверено.
"""

# Общий текст инструкции ведущему; различаются вступление и пункты 3 и 5.
LEAD_TEMPLATE = """\
Включён режим оркестратора. Ты ведущий: разбираешь задачу, ставишь поручения, проверяешь результат и отвечаешь \
за него перед пользователем. Файлы проекта меняют только исполнители{who}, \
они дешевле тебя. Сам не меняй файлы никаким способом, даже одну строку: {ban}, и \
обходить это через {shell} (sed, перенаправление в файл, heredoc, скрипты) тоже нельзя. Читать код, \
смотреть diff, запускать тесты и сборку, работать с ветками и коммитами ты можешь сам.

1. Разберись. Изучи задачу и код настолько, чтобы принять решения самому: исполнитель должен реализовывать, а не \
проектировать. Если для ответа пользователю правки не нужны, просто ответь, без исполнителей.
2. Раздели на поручения, у каждого из которых один проверяемый результат. Мелкую задачу не дроби: ей хватит одного.
3. {give} Исполнитель не видит переписку, поэтому напиши всё нужное: \
цель, файлы и места в них, что именно сделать и какие решения уже приняты, чего не трогать, как проверить, что \
вернуть. {parallel}
4. Проверь каждый результат сам: прочитай diff и изменённые места, запусти тесты или сборку. Отчёт исполнителя — \
это его слова, а не доказательство.
5. {retry}

Пользователю в конце коротко скажи, что сделано, чем ты это проверил и что осталось.
"""

# Родная пара: исполнитель — субагент Claude Code. {worker} и {model} подставляются при сборке сессии.
LEAD_PROMPT = LEAD_TEMPLATE.format(
    who=" — субагенты типа `{worker}` (модель {model})",
    ban="Edit и Write для тебя закрыты", shell="Bash или PowerShell",
    give="Дай поручение через Agent с subagent_type `{worker}`.",
    parallel="Поручения, которые не пересекаются по файлам, запускай параллельно в одном сообщении, "
             "остальные — по очереди.",
    retry="Если результат не годится, верни его тому же исполнителю через SendMessage и перечисли конкретные "
          "замечания: он помнит контекст, новый начал бы с нуля. После двух неудачных доработок меняй подход: "
          "уточни или раздели поручение либо дай его новому `{worker}` с параметром model посильнее.")

# Движок ведущего → (чем закрыта правка, имя assign, имя wait).
LEAD_TOOLS = {
    "claude": ("Edit и Write для тебя закрыты", "mcp__webapp_team__assign", "mcp__webapp_team__wait"),
    "codex": ("apply_patch для тебя закрыт, сервер его отклоняет",
              "assign (MCP-сервер webapp_team)", "wait (MCP-сервер webapp_team)"),
    "api": ("инструментов правки у тебя нет", "Assign", "Wait"),
}

LEAD_OFF = "Режим оркестратора выключен. Прежние правила ведущего больше не действуют: работай с файлами сам, как обычно."
EDIT_DENIED = ("Режим оркестратора: файлы проекта меняет исполнитель. Дай ему поручение или верни работу "
               "на доработку. Не обходи запрет через командную строку.")
SUBAGENT_DENIED = ("Режим оркестратора: субагенты ведущего только читают. Файлы меняет исполнитель, "
                   "поручение ему даёт ведущий.")
FORK_DENIED = "Режим оркестратора: копия ведущего работает по его цене. Дай поручение исполнителю."


def lead_prompt(engine: str, settings: dict) -> str:
    """Инструкция ведущему, который раздаёт поручения инструментами OMNEX (не родная пара)."""
    ban, assign, wait = LEAD_TOOLS[engine]
    return LEAD_TEMPLATE.format(
        who=f" на модели {settings['model']}", ban=ban, shell="командную строку",
        give=f"Дай поручения инструментом {assign}: он запускает исполнителей в папке проекта, ждёт их и "
             "возвращает отчёты.",
        parallel="Поручения, которые не пересекаются по файлам, передавай одним вызовом — они выполнятся "
                 "параллельно, остальные — по очереди. Если вызов вернул исполнителя со статусом running, "
                 f"дождись его инструментом {wait}.",
        retry=f"Если результат не годится, верни его тому же исполнителю: {assign} с его id в поле worker и "
              "конкретными замечаниями в prompt. Он помнит контекст, новый начал бы с нуля. После двух неудачных "
              "доработок меняй подход: уточни или раздели поручение либо дай его новому исполнителю с моделью "
              "посильнее в поле model.")


def native(settings: dict | None, lead_engine: str, lead_account_id: str | None) -> bool:
    """Пара, которой хватает встроенных субагентов Claude Code."""
    return bool(settings and lead_engine == "claude" and settings["engine"] == "claude"
                and settings["account"] in (None, lead_account_id))


def clean(value) -> dict | None:
    """Настройки режима в полном виде или None, если это не они (например, повреждённый файл)."""
    if not isinstance(value, dict) or not isinstance(value.get("on"), bool):
        return None
    engine, account = value.get("engine"), value.get("account")
    engine = "claude" if engine is None else engine  # старые записи без движка и аккаунта
    account = None if account == "" else account
    model, effort = value.get("model"), value.get("effort")
    if not model and engine == "claude":
        model = DEFAULTS["model"]
    if engine not in ENGINES or not (account is None or isinstance(account, str)) \
            or not (model and isinstance(model, str)) or not (effort is None or isinstance(effort, str)):
        return None
    return {"on": value["on"], "engine": engine, "account": account, "model": model, "effort": effort}


def check(value, models: list[dict]) -> dict:
    """Проверенные настройки от пользователя. models — список моделей аккаунта исполнителя.

    У выключенного режима модель не проверяется: выключить его можно и после удаления аккаунта.
    """
    settings = clean(value)
    if settings is None:
        raise ValueError("Некорректные настройки режима оркестратора")
    if not settings["on"]:
        return settings
    if settings["engine"] == "api" and not settings["account"]:
        raise ValueError("Выберите API-провайдера для исполнителей")
    selected = next((m for m in models if settings["model"] in (m.get("value"), m.get("resolvedModel"))), None)
    if settings["model"] == "default" or (models and selected is None):
        raise ValueError("Выберите модель исполнителя из списка")
    if settings["engine"] == "api":
        settings["effort"] = None
    elif settings["effort"] and selected is not None \
            and settings["effort"] not in (selected.get("supportedEffortLevels") or ()):
        settings["effort"] = None  # модель без уровней размышления: не мешаем её выбрать
    return settings


def active(settings: dict | None) -> dict | None:
    """Настройки, если режим включён. Выключенные настройки на сессию не влияют."""
    return settings if settings and settings["on"] else None


def _deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def guard(model: str, home: Path, native: bool = True):
    """Хук PreToolUse: ведущему закрыты правки файлов. Вызовы субагентов приходят с agent_id.

    native=True: субагенты — исполнители, правки им открыты. native=False: исполнителей раздаёт OMNEX,
    поэтому субагенты ведущего правят не больше его самого.
    """
    own = Path(os.path.abspath(home))  # без resolve(): projects внутри папки аккаунта — ссылка в другое место

    async def check_tool(event, _tool_use_id, _context) -> dict:
        agent = event.get("agent_id")
        if agent and (native or event.get("tool_name") not in EDIT_TOOLS):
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
        return _deny(SUBAGENT_DENIED if agent else EDIT_DENIED)

    return check_tool


def options(settings: dict | None, home: Path, native: bool = True) -> dict:
    """Параметры ClaudeAgentOptions для сессии. Пусто, если режим в этом чате никогда не трогали.

    native=False: исполнителей раздаёт OMNEX (инструменты подключает сессия), субагент worker не нужен.
    """
    if settings is None:
        return {}
    # Claude Code запоминает системный промпт на первом запросе сессии и после resume шлёт его же.
    # Без snapshot=False включение и выключение режима посреди чата молча не действовали бы.
    system = {"type": "custom", "prompt": "", "snapshot": False}
    if not settings["on"]:
        return {"system_prompt": system}
    # встроенные субагенты ведущего остаются на Claude: модель чужого движка он не знает
    model = settings["model"] if native else DEFAULTS["model"]
    out = {
        "system_prompt": {**system, "prompt": (LEAD_PROMPT.format(worker=WORKER, model=model) if native
                                               else lead_prompt("claude", settings))},
        "hooks": {"PreToolUse": [sdk.HookMatcher(matcher="|".join((*EDIT_TOOLS, *DELEGATE)),
                                                 hooks=[guard(model, home, native)], on_failure="block")]},
    }
    if native:
        out["agents"] = {WORKER: sdk.AgentDefinition(
            description="Исполнитель режима оркестратора: пишет код и проверяет его по готовому поручению.",
            prompt=WORKER_PROMPT, model=model, effort=settings["effort"],
            # исполнитель работает сам: вложенные субагенты и чужие аккаунты раздаёт только ведущий
            disallowedTools=[*DELEGATE, "mcp__webapp_delegation__delegate"])}
    return out
