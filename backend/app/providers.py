"""API-провайдеры (tooken.club, OpenRouter и любые OpenAI/Anthropic-совместимые сервисы).

Провайдер — отдельный агент чата наравне с Claude и Codex. Он не запускает CLI:
агент сам ведёт цикл «запрос к модели → вызовы инструментов (api_tools) → результаты → снова модель»
с потоковой выдачей и карточками разрешений по режиму чата. Модели Claude идут через
Anthropic Messages API (/v1/messages), остальные — через Chat Completions
(/v1/chat/completions). Если провайдер отвечает, что модель не поддерживает выбранный
endpoint, ход повторяется через другой протокол, и выбор запоминается.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import threading
import time
import uuid
from typing import TYPE_CHECKING, Any

from .integrations.providers import ApiError, StreamCall, MAX_OUTPUT, protocol_for, stream_step
from . import api_tools, orchestrator, skills
from .config import norm_path

if TYPE_CHECKING:
    from .runner import Manager

log = logging.getLogger(__name__)

HISTORY_BUDGET = 400_000  # символов истории в запросе; старые сообщения отбрасываются


def model_list(account) -> list[dict]:
    """Модели аккаунта в едином виде (старые записи хранились как id/name)."""
    models = {}
    for model in account.models or ():
        value = model.get("value") or model.get("id")
        if value:
            models[value] = {**model, "value": value, "displayName": model.get("displayName") or model.get("name") or value}
    for value in account.manual_model_ids:
        models.setdefault(value, {"value": value, "displayName": value})["manual"] = True
    return list(models.values())


def _size(m: dict) -> int:
    size = len(m.get("content") or "")
    if m.get("tool_calls"):
        size += len(json.dumps(m["tool_calls"], ensure_ascii=False))
    return size


def _trim(messages: list[dict]) -> list[dict]:
    """Последние сообщения в пределах бюджета; история всегда начинается с запроса пользователя."""
    total, out = 0, []
    for m in reversed(messages):
        size = _size(m)
        if out and total + size > HISTORY_BUDGET and m["role"] == "user":
            out.append(m)
            break
        total += size
        out.append(m)
    out.reverse()
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


def system_prompt(cwd: str, tools: list[dict] | None, model: str = "", provider: str = "",
                  folders: list[str] | tuple[str, ...] | None = None) -> str:
    names = ", ".join(t["name"] for t in tools or [])
    shell = ("Windows; команды — через Bash (Git Bash) или PowerShell" if os.name == "nt" else "Unix; команды — через Bash")
    base = (f"Ты — ИИ-агент в веб-приложении для работы с проектами. Рабочая папка проекта: {cwd}\n"
            f"Система: {shell}. Сегодня {time.strftime('%Y-%m-%d')}, местное время ПК {time.strftime('%H:%M')}.\n")
    extra = [folder for folder in (folders or ()) if folder and norm_path(folder) != norm_path(cwd)]
    if extra:
        # проект из нескольких папок: остальные тоже доступны, относительные пути — от рабочей папки
        base += f"Другие папки этого проекта (тоже доступны): {', '.join(extra)}\n"
    if model:
        # Без этого модели, обученные на чужих диалогах, по набору инструментов «узнают» себя
        # как Claude и называют чужое имя.
        via = f" через API-провайдера «{provider}»" if provider else ""
        base += (f"Ты работаешь на модели {model}{via}. Если спрашивают, что ты за модель, называй именно её "
                 "и не выдавай себя за другую модель или другую компанию.\n")
    if not tools:
        return base + "Инструменты недоступны: отвечай по тексту разговора. Отвечай на языке пользователя."
    edits = ("Перед правкой файла прочитай его; правь через Edit (точный уникальный фрагмент) или Write. "
             if any(t["name"] == "Edit" for t in tools) else "")
    prompt = base + (
        f"Доступные инструменты: {names}.\n"
        "Работай с проектом сам через инструменты: не проси пользователя прислать файлы — найди и прочитай их "
        "(Glob, Grep, Read). Для чтения и поиска не используй команды оболочки. "
        f"{edits}Пути — абсолютные или относительно рабочей папки. "
        "Если инструмент вернул ошибку, исправь вызов и продолжай. Многошаговую работу веди по плану через TodoWrite: перед финальным ответом обязательно обнови план — отметь выполненные пункты completed, а неактуальные убери. "
        "Когда задача выполнена, кратко сообщи результат. Если вёл план через TodoWrite, к финальному ответу незавершённых пунктов остаться не должно. Отвечай на языке пользователя.")
    if "Chats" in names:
        prompt += ("\nДиалоги (история чатов OMNEX) этого проекта доступны инструментом Chats; это не файлы в папке "
                   "проекта. Для отчётов и вопросов о переписке сначала вызови Chats с action=list (since/until — "
                   "местное время), затем action=read с chat_id, а не ищи чаты по файлам.")
    return prompt


# --- агент чата ---
MAX_STEPS = 100
MAX_CONTINUE = 3  # сколько раз подряд автоматически продолжать ответ, оборванный лимитом длины
CONTINUE_PROMPT = ("Твой предыдущий ответ оборвался по лимиту длины вывода. Не начинай рассуждение заново: "
                   "продолжи с места обрыва, рассуждай короче и сразу переходи к действию — вызову инструмента "
                   "или ответу пользователю.")
_NO_MAX_TOKENS: set[tuple[str, str]] = set()  # (аккаунт, модель), где провайдер отверг max_tokens


def job_parts(job: tuple) -> tuple[str, list[dict], list[str] | None, str | None]:
    """(text, images, skill_mentions, item_id) из сообщения очереди; старый формат без id тоже читается."""
    if len(job) == 3:
        return job[0], job[1], job[2], None
    return job


class ApiWorker:
    """Агент API-провайдера с тем же интерфейсом, что runner.Worker и CodexWorker."""

    lead = False  # ведущий режима оркестратора; определяется в начале хода

    def __init__(self, mgr: Manager, sid: str, data: dict):
        self.mgr, self.sid, self.data = mgr, sid, data
        self.cwd = data.get("cwd")
        self.items: list[dict] = []
        self.index: dict[str, dict] = {}
        self.seq = 0
        self.queue: asyncio.Queue = asyncio.Queue()
        self.busy = False
        self.closing = False
        self.client = None
        self.pending_job = None
        self.model: str | None = None
        self.context: int | None = data.get("context")
        self.started_turn = 0.0
        self.cancel = threading.Event()
        self.calls: list[StreamCall] = []
        self.perms: dict[str, tuple[asyncio.Future, dict]] = {}
        self.always: set[str] = set()  # инструменты, разрешённые «всегда» в этой сессии
        try:
            self.account = mgr.account_for(sid, "api")
        except ValueError:
            self.account = None
        self.task = asyncio.create_task(self._main(), name=f"api:{sid}")

    # --- события ---
    def _emit(self, ev: dict) -> None:
        self.seq += 1
        self.mgr.publish(self.sid, {"type": "event", "sid": self.sid, "seq": self.seq, "ev": ev})

    def _add(self, item: dict) -> dict:
        self.items.append(item)
        self.index[item["id"]] = item
        self._emit({"op": "add", "item": item})
        return item

    def _patch(self, item_id: str, **fields: Any) -> None:
        item = self.index.get(item_id)
        if item is not None:
            item.update(fields)
            self._emit({"op": "patch", "id": item_id, "set": fields})

    def _note(self, text: str) -> None:
        self._add({"kind": "note", "id": f"note:{uuid.uuid4().hex}", "text": text})

    def state(self) -> dict:
        return {"running": self.busy, "queued": self.queue.qsize(), "model": self.model,
                "started": self.started_turn if self.busy else None, "context": self.context}

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        if busy:
            self.started_turn = time.time()
        self._emit({"op": "state", **self.state()})
        self.mgr.publish_all({"type": "status", "sid": self.sid, "running": busy})

    def snapshot(self) -> dict:
        return {"type": "snapshot", "sid": self.sid, "cwd": self.cwd, "items": list(self.items), "engine": "api",
                "seq": self.seq, "state": self.state(), "prefs": self.mgr.prefs.get(self.sid)}

    # --- цикл ---
    async def _main(self) -> None:
        try:
            while True:
                try:
                    job = await asyncio.wait_for(self.queue.get(), timeout=self.mgr.cfg.idle_timeout)
                except asyncio.TimeoutError:
                    if self.queue.empty():
                        break
                    continue
                if job is None:
                    continue
                text, images, skill_mentions, item_id = job_parts(job)
                self._clear_queued(item_id)
                self._set_busy(True)
                try:
                    await self._turn(text, images, skill_mentions)
                except ApiError as exc:
                    name = self.account.name if self.account else "Провайдер"
                    self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}",
                               "text": f"{name}: {exc.message} (HTTP {exc.status})"})
                except ValueError as exc:
                    self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": str(exc)})
                except Exception as exc:
                    log.exception("API-агент %s: ошибка хода", self.sid)
                    self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": f"{type(exc).__name__}: {exc}"})
                finally:
                    self._deny_all("Ход завершён")
                    for item in self.items:
                        if item.get("streaming"):
                            self._patch(item["id"], streaming=False)
                    self._set_busy(False)
        finally:
            self.closing = True
            self._deny_all("Сессия закрыта")
            if self.busy:
                self._set_busy(False)
            self.mgr.worker_done(self)

    def _model(self, account) -> tuple[str, dict]:
        models = model_list(account)
        if not models:
            raise ValueError(f"У провайдера «{account.name}» нет моделей. Обновите список моделей в разделе «API-провайдеры».")
        wanted = self.mgr.prefs.get(self.sid)["model"]
        selected = next((m for m in models if m["value"] == wanted), None) or models[0]
        return selected["value"], selected

    def _current_cwd(self) -> str:
        chat = self.mgr.conversations.owners.get(self.sid) if getattr(self.mgr, "conversations", None) else None
        cwd = (chat.data.get("cwd") if chat else None) or self.cwd
        self.cwd = cwd
        return cwd

    def _folders(self, cwd: str) -> tuple[str, ...]:
        """Все папки проекта (рабочая папка первой) или только рабочая папка."""
        getter = getattr(self.mgr, "session_folders", None)
        folders = tuple(getter(self.sid)) if getter else ()
        return (cwd, *[f for f in folders if norm_path(f) != norm_path(cwd)])

    def _skill_folders(self, cwd: str) -> list[str]:
        """Папки для проектных скиллов; у простого чата пусто — только личные."""
        getter = getattr(self.mgr, "session_skill_folders", None)
        return list(getter(self.sid)) if getter else [cwd]

    async def _turn(self, text: str, images: list[dict], skill_mentions: list[str] | None = None) -> None:
        self.account = account = self.mgr.account_for(self.sid, "api")
        model, info = self._model(account)
        self.model = model
        self._emit({"op": "state", **self.state()})
        cwd = self._current_cwd()
        folders = self._folders(cwd)
        skill_folders = self._skill_folders(cwd)
        started = time.monotonic()
        self.cancel = threading.Event()
        self.calls = []
        if info.get("vision") is False and images:
            images = []
            self._note(f"Модель {info['displayName']} не принимает изображения — отправлен только текст.")
        key = (account.id, model)
        protocol = self.mgr.api_protocols.get(key) or protocol_for(model)
        team = getattr(self.mgr, "team", None)
        is_worker = bool(team and team.is_worker(self.sid))
        settings = None if is_worker else self.mgr.prefs.get(self.sid).get("orchestrator")
        self.lead = bool(orchestrator.active(settings))
        lead_text = "\n\n" + orchestrator.lead_prompt("api", settings) if self.lead else ""
        tools = None if key in self.mgr.api_no_tools else api_tools.definitions(lead=self.lead, worker=is_worker)
        loop = asyncio.get_running_loop()

        transcript = self.data.setdefault("messages", [])
        history = _trim(transcript)
        turn_start = len(history)
        note = f"\n\n[приложено изображений: {len(images)}]" if images else ""
        turn: list[dict] = [{"role": "user", "content": (text or "(изображение)") + note}]
        skill_context = ""
        if skill_mentions:
            catalog = await asyncio.to_thread(skills.api_skills, skill_folders, skill_mentions)
            selected = [{"name": name, "path": catalog[name]["path"], "instructions": catalog[name]["body"]}
                        for name in skill_mentions if name in catalog]
            if selected:
                skill_context = ("\n\nЛокальные скиллы, вызванные пользователем. Применяй их к текущей задаче "
                                 "с учётом доступных инструментов и разрешений чата. "
                                 "Относительные пути в скилле отсчитывай от его папки.\n"
                                 + json.dumps(selected, ensure_ascii=False))
        total: dict[str, int] = {}
        open_items: dict[str, dict] = {}
        streamed = [False]

        def on_delta(kind: str, delta: str) -> None:
            streamed[0] = True
            item = open_items.get(kind)
            if item is None:
                if kind == "text" and "thinking" in open_items:
                    self._patch(open_items.pop("thinking")["id"], streaming=False)
                item = open_items[kind] = self._add({"kind": kind, "id": f"{kind}:{uuid.uuid4().hex}",
                                                     "text": "", "streaming": True})
            item["text"] += delta
            self._emit({"op": "delta", "id": item["id"], "text": delta})

        def emit(kind: str, delta: str) -> None:
            loop.call_soon_threadsafe(on_delta, kind, delta)

        limit = [None if key in _NO_MAX_TOKENS else MAX_OUTPUT]

        async def request(proto: str, imgs: list[dict], tl) -> dict:
            messages = history + turn
            if skill_context:
                user_message = messages[turn_start]
                messages[turn_start] = {**user_message, "content": user_message["content"] + skill_context}
            return await asyncio.to_thread(stream_step, proto, account.base_url or "", account.token or "", model,
                                           system_prompt(cwd, tl, model, account.name, folders) + (lead_text if tl else ""),
                                           messages, imgs, turn_start, tl,
                                           self.cancel, emit, self.calls, limit[0])

        def close_streams() -> None:
            for item in open_items.values():
                self._patch(item["id"], streaming=False)
            open_items.clear()

        steps = continued = 0
        try:
            while True:
                steps += 1
                streamed[0] = False
                try:
                    step = await request(protocol, images, tools)
                except ApiError as exc:
                    if streamed[0]:
                        raise
                    if exc.bad_max_tokens and limit[0] and protocol == "openai":
                        limit[0] = None  # провайдер не принял наш лимит — пусть действует его собственный
                        _NO_MAX_TOKENS.add(key)
                        step = await request(protocol, images, tools)
                    elif exc.wrong_endpoint:
                        protocol = "openai" if protocol == "anthropic" else "anthropic"
                        step = await request(protocol, images, tools)
                        self.mgr.api_protocols[key] = protocol
                    elif exc.no_vision and images:
                        self._note(f"Модель {info['displayName']} не принимает изображения — отправлен только текст.")
                        images = []
                        step = await request(protocol, images, tools)
                    elif exc.no_tools and tools:
                        self._note(f"Модель {info['displayName']} не поддерживает инструменты — она ответит без доступа к проекту.")
                        tools = None
                        self.mgr.api_no_tools.add(key)
                        step = await request(protocol, images, tools)
                    else:
                        raise
                await asyncio.sleep(0)  # доставить последние дельты из потока
                close_streams()
                for k, v in step["usage"].items():
                    total[k] = total.get(k, 0) + v if k == "output_tokens" else v
                content = step["text"]
                if step["truncated"] and not step["tool_calls"] and not content.strip() and step["reasoning"]:
                    # Рассуждение без вызовов инструментов провайдеру обратно не отправляется —
                    # сохраняем оборванный черновик в тексте, чтобы модель не начинала план заново.
                    content = "[Черновик рассуждения, оборван лимитом длины ответа]\n" + step["reasoning"]
                turn.append({"role": "assistant", "content": content, "reasoning": step["reasoning"],
                             **({"tool_calls": step["tool_calls"]} if step["tool_calls"] else {})})
                if self.cancel.is_set():
                    break
                if not step["tool_calls"]:
                    if step["truncated"] and continued < MAX_CONTINUE:
                        continued += 1
                        self._note("Ответ модели оборвался по лимиту длины — агент продолжает автоматически.")
                        turn.append({"role": "user", "content": CONTINUE_PROMPT})
                        continue
                    if step["truncated"]:
                        self._note("Ответ модели снова оборвался по лимиту длины. Напишите «продолжай» "
                                   "или попросите действовать короче.")
                    elif not step["text"].strip():
                        self._note("Модель закончила ход без текстового ответа. Напишите «продолжай», "
                                   "чтобы агент продолжил.")
                    break
                continued = 0
                for call in step["tool_calls"]:
                    content, is_error = await self._run_tool(call, cwd, folders)
                    turn.append({"role": "tool", "tool_call_id": call["id"], "name": call["name"],
                                 "content": content, "is_error": is_error})
                if self.cancel.is_set():
                    break
                if steps >= MAX_STEPS:
                    self._note(f"Достигнут предел в {MAX_STEPS} шагов за один ответ. Напишите «продолжай», чтобы агент продолжил.")
                    break
        finally:
            close_streams()
            # Оборванный ход сохраняем целым: у каждого вызова инструмента должен быть результат.
            done = {m["tool_call_id"] for m in turn if m["role"] == "tool"}
            for m in turn:
                for c in m.get("tool_calls") or []:
                    if c["id"] not in done:
                        turn.append({"role": "tool", "tool_call_id": c["id"], "name": c["name"],
                                     "content": "Не выполнено: ход прерван", "is_error": True})
            if turn[-1]["role"] != "assistant":
                turn.append({"role": "assistant", "content": "(ход прерван)"})
            for m in turn:
                if not m.get("tool_calls"):
                    m.pop("reasoning", None)  # рассуждения нужны провайдеру только рядом с вызовами инструментов
            transcript.extend(turn)
            context = sum(int(total.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "output_tokens"))
            self.context = context or self.context
            self.data["context"] = self.context
            try:
                self.mgr.api.save(self.data)
            except OSError:
                log.exception("Не удалось сохранить историю API-агента %s", self.sid)
        stopped = self.cancel.is_set()
        if stopped:
            self._add({"kind": "error", "id": f"err:{uuid.uuid4().hex}", "text": "Остановлено пользователем"})
        self._add({"kind": "result", "id": f"res:{uuid.uuid4().hex}",
                   "duration_ms": int((time.monotonic() - started) * 1000), "num_turns": steps,
                   "is_error": stopped, "usage": total or None, "subtype": "success", "errors": None})

    # --- инструменты и разрешения ---
    @staticmethod
    def _extra_roots(folders: tuple[str, ...], cwd: str) -> tuple[str, ...]:
        """Остальные папки проекта, кроме рабочей."""
        return tuple(f for f in folders if norm_path(f) != norm_path(cwd))

    def _decision(self, name: str, args: dict, cwd: str, folders: tuple[str, ...] = ()) -> str:
        """allow / ask / deny по режиму разрешений чата."""
        mode = self.mgr.prefs.get(self.sid)["mode"]
        if mode == "bypassPermissions" or name in self.always:
            return "allow"
        uploads = str(self.mgr.cfg.data_dir / "uploads")
        path = api_tools.target_path(name, args, cwd)
        # проект из нескольких папок: все его папки и загрузки — «в проекте»
        in_project = path is None or api_tools.inside(cwd, path, (*self._extra_roots(folders, cwd), uploads))
        if name in api_tools.READ_TOOLS:
            return "allow" if in_project else "ask"
        if mode == "plan":
            return "deny"
        if name in api_tools.EDIT_TOOLS:
            return "allow" if mode == "acceptEdits" and in_project else "ask"
        return "ask"

    async def _run_tool(self, call: dict, cwd: str, folders: tuple[str, ...] = ()) -> tuple[str, bool]:
        name, args = call["name"], call["input"] if isinstance(call["input"], dict) else {}
        item = self._add({"kind": "tool", "id": call["id"], "name": name, "input": args, "result": None})
        if "_invalid_json" in args:
            result = ("Аргументы инструмента — некорректный JSON. Повторите вызов с правильным JSON.", True)
        elif self.lead and name in api_tools.EDIT_TOOLS:
            result = (orchestrator.EDIT_DENIED, True)
        elif self.lead and name in api_tools.TEAM_TOOLS:
            result = await self._team_call(name, args)
        else:
            decision = self._decision(name, args, cwd, folders)
            if decision == "ask":
                decision, message = await self._ask(name, args, call["id"], cwd, folders)
            else:
                message = None
            if decision == "deny":
                text = message or ("Режим планирования: изменения и команды запрещены. Опишите план, не выполняя его."
                                   if self.mgr.prefs.get(self.sid)["mode"] == "plan" else "Пользователь запретил это действие")
                result = (text, True)
            elif self.cancel.is_set():
                result = ("Остановлено пользователем", True)
            elif name == "Chats":
                bridge = getattr(self.mgr, "chat_history", None)
                if bridge is None:
                    result = ("История чатов OMNEX недоступна", True)
                else:
                    try:
                        data = await asyncio.to_thread(bridge.query, self.sid, args)
                        result = (json.dumps(data, ensure_ascii=False), bool(isinstance(data, dict) and data.get("error")))
                    except ValueError as exc:
                        result = (str(exc), True)
            else:
                result = await asyncio.to_thread(api_tools.run, name, args, cwd, self.cancel)
        self._patch(item["id"], result={"text": result[0], "is_error": result[1]})
        return result

    async def _team_call(self, name: str, args: dict) -> tuple[str, bool]:
        """Поручение исполнителям или ожидание их отчётов: без запроса разрешения."""
        if self.cancel.is_set():
            return "Остановлено пользователем", True
        from .team import Call
        try:
            data = await self.mgr.team.call(Call(sid=self.sid, action=api_tools.TEAM_TOOLS[name],
                                                 tasks=args.get("tasks") or []))
        except ValueError as exc:
            return str(exc), True
        return json.dumps(data, ensure_ascii=False), bool(data.get("error"))

    async def _ask(self, name: str, args: dict, call_id: str, cwd: str, folders: tuple[str, ...] = ()) -> tuple[str, str | None]:
        token = secrets.token_urlsafe(9)
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        path = api_tools.target_path(name, args, cwd)
        title = {"Bash": "Выполнить команду", "PowerShell": "Выполнить команду PowerShell", "Write": "Записать файл",
                 "Edit": "Изменить файл", "WebFetch": "Открыть страницу"}.get(name, f"Использовать {name}")
        reason = None if path is None or api_tools.inside(cwd, path, self._extra_roots(folders, cwd)) else "Путь вне папки проекта"
        item = self._add({"kind": "permission", "id": f"perm:{token}", "token": token, "tool": name, "input": args,
                          "tool_use_id": call_id, "title": title, "reason": reason,
                          "description": args.get("description") or None, "can_always": True, "state": "pending"})
        self.perms[token] = (fut, item)
        self.mgr.publish_all({"type": "attention", "sid": self.sid, "tool": name})
        if getattr(self.mgr, "hooks", None):
            self.mgr.hooks.attention(self.sid, name)
        try:
            choice, message, _ = await fut
        finally:
            self.perms.pop(token, None)
        self._patch(item["id"], state={"allow": "allowed", "always": "always"}.get(choice, "denied"))
        if choice == "always":
            self.always.add(name)
        return ("allow" if choice in ("allow", "always") else "deny"), message

    def _deny_all(self, message: str) -> None:
        for fut, _ in list(self.perms.values()):
            if not fut.done():
                fut.set_result(("deny", message, None))

    # --- управление ---
    def _take_entries(self) -> list:
        entries = []
        while not self.queue.empty():
            entries.append(self.queue.get_nowait())
        return entries

    def _put_entries(self, entries: list) -> None:
        for entry in entries:
            self.queue.put_nowait(entry)

    @staticmethod
    def _entry_item_id(entry) -> str | None:
        return None if entry is None else job_parts(entry)[3]

    def _clear_queued(self, item_id: str | None) -> None:
        if item_id and (item := self.index.get(item_id)) and item.get("queued"):
            self._patch(item_id, queued=False)

    def _cancel_queue(self) -> None:
        for entry in self._take_entries():
            item_id = self._entry_item_id(entry)
            if item_id and (item := self.index.get(item_id)) and not item.get("cancelled"):
                self._patch(item_id, queued=False, cancelled=True)

    def cancel_queued(self, item_id: str) -> bool:
        entries = self._take_entries()
        target = next((e for e in entries if self._entry_item_id(e) == item_id), None)
        if target is None:
            self._put_entries(entries)
            return False
        self._put_entries([e for e in entries if e is not target])
        self._patch(item_id, queued=False, cancelled=True)
        self._emit({"op": "state", **self.state()})
        return True

    async def send_queued_now(self, item_id: str) -> bool:
        entries = self._take_entries()
        pos = next((i for i, e in enumerate(entries) if self._entry_item_id(e) == item_id), None)
        if pos is None:
            self._put_entries(entries)
            return False
        selected = entries[pos]
        rest = entries[:pos] + entries[pos + 1:]
        rest.insert(0, selected)
        self._put_entries(rest)
        self._emit({"op": "state", **self.state()})
        await self.interrupt()
        return True

    async def interrupt(self) -> None:
        """Прервать текущий ход, сохранив очередь."""
        if not self.busy:
            return
        if getattr(self.mgr, "browser", None):
            self.mgr.browser.finish(self.sid)
        self.cancel.set()
        if team := getattr(self.mgr, "team", None):
            team.interrupt(self.sid)  # иначе ход висел бы в ожидании исполнителей
        self._deny_all("Пользователь остановил выполнение")
        for call in list(self.calls):
            await asyncio.to_thread(call.close)

    def send(self, text: str, images: list[dict], *, skill_mentions: list[str] | None = None) -> None:
        media = [f"data:{im['media_type']};base64,{im['data']}" for im in images]
        queued = self.busy or not self.queue.empty()
        item = self._add({"kind": "user", "id": f"u:{uuid.uuid4().hex}", "text": text, "images": len(images),
                          "media": media, **({"queued": True} if queued else {})})
        self.queue.put_nowait((text, images, skill_mentions, item["id"]))
        if self.busy or queued:
            self._emit({"op": "state", **self.state()})

    async def stop(self) -> None:
        self._cancel_queue()
        self._emit({"op": "state", **self.state()})
        await self.interrupt()

    async def apply_prefs(self, model: str | None, mode: str | None, effort_changed: bool = False) -> None:
        return None  # модель и режим читаются на каждом шаге

    def resolve(self, token: str, choice: str, message: str | None, updated_input: dict | None) -> bool:
        entry = self.perms.get(token)
        if not entry or entry[0].done():
            return False
        entry[0].set_result((choice, message, updated_input))
        return True
