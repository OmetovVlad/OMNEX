"""Автопродолжение после лимита подписки.

Ход агента, оборванный лимитом Claude или Codex, запоминается вместе со временем сброса.
Когда лимит восстановился, агент продолжает работу сам. Любое сообщение пользователя в этом чате —
с того же или с другого профиля — отменяет ожидание: задачу уже продолжили.

Воркеры помечают ошибку лимита полем limit (claude_limit, codex_limit), остальное LimitWaits узнаёт
из событий ленты. Ожидания лежат в data/limit-waits.json и переживают перезапуск сервера.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .infrastructure.json_storage import save_json

log = logging.getLogger(__name__)

TICK = 10.0
MARGIN = 60  # CLI показывает время сброса с точностью до минуты
SAME_RESET = 900  # время из текста и из окна лимита относится к одному сбросу
RECOVERED = 0.9  # окно свободно, если занято меньше: замер параллельного чата мог устареть на мгновение
RETRY_DELAYS = (0, 300, 900, 1800, 3600)  # пауза после попыток, которые сразу снова упёрлись в лимит
MAX_OVERDUE = 24 * 3600  # сервер был выключен дольше — сам уже не продолжаем

RESUME_PROMPT = (
    "[WebApp] Работа остановилась из-за лимита подписки, теперь её можно продолжить. Продолжи с того же места: "
    "проверь, что уже сделано и чем закончились прерванные субагенты и команды, и не повторяй готовое. "
    "Если последнее сообщение пользователя осталось без ответа — выполни его. "
    "Если всё уже закончено, коротко скажи об этом."
)
RESUME_NOTE = "Лимит обновился — продолжаю работу"
MANUAL_NOTE = "Продолжаю работу после лимита"
OVERDUE_NOTE = "Лимит обновился, пока сервер был выключен. Напишите «Продолжи», чтобы возобновить работу"
GIVE_UP_NOTE = "Лимит так и не восстановился — больше не продолжаю сам. Напишите «Продолжи», когда он обновится"

LIMIT_TEXT = re.compile(r"You['’]ve (?:hit|reached) your (?:[\w-]+ ){0,3}limit\b", re.I)
RESET_TEXT = re.compile(
    r"(?:resets|try again at)\s+"
    r"(?:(?P<month>[A-Z][a-z]{2})[a-z]*\.? (?P<day>\d{1,2})(?:st|nd|rd|th)?(?:,? (?P<year>\d{4}))?,? (?:at )?)?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))? ?(?P<half>[ap])m"
    r"(?: \((?P<zone>[\w/+-]+)\))?", re.I)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
# Окна, общие для всех моделей. Недельный лимит Opus не мешает продолжить на другой модели.
COMMON_WINDOWS = ("five_hour", "seven_day", "primary", "secondary")


def parse_reset(text: str, now: float) -> float | None:
    """Время сброса из сообщения CLI: «resets 9am (Asia/Tomsk)», «try again at Dec 10th, 2026 2:45 PM»."""
    found = RESET_TEXT.search(text)
    if not found:
        return None
    try:
        zone = ZoneInfo(found["zone"]) if found["zone"] else None
    except (KeyError, ValueError, OSError):
        zone = None  # CLI пишет время в поясе этого ПК
    current = datetime.fromtimestamp(now, zone)
    try:
        at = current.replace(hour=int(found["hour"]) % 12 + (12 if found["half"].lower() == "p" else 0),
                             minute=int(found["minute"] or 0), second=0, microsecond=0)
        if found["month"]:
            at = at.replace(year=int(found["year"] or at.year), month=MONTHS.index(found["month"].lower()) + 1,
                            day=int(found["day"]))
            if not found["year"] and at < current - timedelta(days=180):
                at = at.replace(year=at.year + 1)  # сброс в январе, а сейчас декабрь
        elif at.timestamp() < now - SAME_RESET:
            at += timedelta(days=1)
    except ValueError:
        return None
    return at.timestamp()


def exhausted(window: dict | None, now: float) -> bool:
    window = window or {}
    if (window.get("resetsAt") or 0) <= now:
        return False
    # У Claude есть статус: при 100% ход ещё может идти за счёт дополнительного использования.
    return window["status"] == "rejected" if window.get("status") else (window.get("utilization") or 0) >= 1


def find_limit(text: str, windows: dict | None, now: float | None = None) -> dict | None:
    """Лимит подписки в тексте ошибки: когда и какое окно сбросится. None — ждать нечего."""
    if not LIMIT_TEXT.search(text):
        return None  # перегрузка сервера, модель только за кредиты и т. п.
    now = time.time() if now is None else now
    until = parse_reset(text, now)
    spent = {key: w["resetsAt"] for key, w in (windows or {}).items() if exhausted(w, now)}
    if until is not None:
        spent = {key: at for key, at in spent.items() if abs(at - until) <= SAME_RESET}
    if not spent:
        return {"until": until, "window": None} if until is not None else None
    key = max(spent, key=lambda k: spent[k])
    return {"until": spent[key], "window": key}


def claude_limit(error: str, text: str, limits: dict | None, account: str) -> dict | None:
    found = find_limit(text, (limits or {}).get("windows")) if error == "rate_limit" else None
    return found and {**found, "engine": "claude", "account": account}


def codex_limit(text: str, windows: dict | None, account: str) -> dict | None:
    found = find_limit(text, windows)
    return found and {**found, "engine": "codex", "account": account}


class LimitWaits:
    def __init__(self, mgr):
        self.mgr = mgr
        self.path = mgr.cfg.data_dir / "limit-waits.json"
        try:
            self.items: dict[str, dict] = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            self.items = {}
        self.hits: dict[str, dict] = {}  # чат → лимит, на котором остановился текущий ход
        self.fruitless: dict[str, int] = {}  # чат → сколько раз подряд продолжение сразу упёрлось в лимит
        # У заданий по расписанию и сценариев своя обработка лимита и свои повторы.
        self.skip = lambda sid: False
        self.task: asyncio.Task | None = None

    # --- события ленты ---
    def observe(self, sid: str, msg: dict) -> None:
        """События общего чата или отдельной сессии — ровно то, что видит пользователь."""
        if msg.get("type") != "event":
            return
        ev = msg["ev"]
        if ev["op"] == "add":
            item = ev["item"]
            if item.get("limit"):
                self.hits[sid] = item["limit"]
            elif self._progress(item):  # агент работает: это не остановка на лимите
                self.hits.pop(sid, None)
                self.fruitless.pop(sid, None)
        elif ev["op"] == "state" and not ev.get("running") and not ev.get("queued"):
            if hit := self.hits.pop(sid, None):
                self._wait(sid, hit)

    @staticmethod
    def _progress(item: dict) -> bool:
        kind = item["kind"]
        return (kind in ("tool", "thinking") or (kind == "result" and not item.get("is_error"))
                or (kind == "text" and not LIMIT_TEXT.search(item.get("text") or "")))

    def _wait(self, sid: str, hit: dict) -> None:
        if self.skip(sid):
            return
        tries = self.fruitless.get(sid, 0)
        if tries >= len(RETRY_DELAYS):
            self.fruitless.pop(sid)
            self._drop(sid, GIVE_UP_NOTE)
            return
        until = max(hit["until"] + MARGIN, time.time() + RETRY_DELAYS[tries])
        self.items[sid] = {**hit, "until": until}
        log.info("Чат %s: лимит %s (%s), продолжу %s", sid, hit["engine"], hit["account"],
                 time.strftime("%d.%m %H:%M", time.localtime(until)))
        self._changed(sid)

    # --- состояние ---
    def _changed(self, sid: str) -> None:
        try:
            save_json(self.path, self.items)
        except OSError:
            log.exception("Не удалось сохранить ожидания лимитов")
        self.mgr._publish_all({"type": "limit_wait", "sid": sid, "wait": self.items.get(sid)})

    def cancel(self, sid: str) -> bool:
        """Задачу продолжили без нас, остановили или удалили вместе с чатом."""
        self.hits.pop(sid, None)
        self.fruitless.pop(sid, None)
        if self.items.pop(sid, None) is None:
            return False
        self._changed(sid)
        return True

    def _drop(self, sid: str, note: str) -> None:
        chat = self.mgr.conversations.chats.get(sid)
        if chat:
            chat.discard_recovery()
        self.items.pop(sid, None)
        self._changed(sid)
        self.mgr.add_note(sid, note)

    def limits_changed(self, account: str) -> None:
        """Лимит Claude сбросили раньше срока — не ждём прежнего времени."""
        windows = (self.mgr.limits_by.get(account) or {}).get("windows") or {}
        now = time.time()
        for sid, wait in list(self.items.items()):
            window = windows.get(wait.get("window")) or {}
            if (wait["account"] == account and wait["until"] > now and window.get("status") == "allowed"
                    and (window.get("utilization") or 0) < RECOVERED):
                wait["until"] = now
                self._changed(sid)

    # --- продолжение ---
    async def resume(self, sid: str, engine: str | None = None, note: str = RESUME_NOTE) -> None:
        """engine — кто продолжает; без него — тот, кто остановился на лимите."""
        wait = self.items.pop(sid, None)
        if wait is None:
            raise ValueError("Задачу уже продолжили")
        self._changed(sid)
        self.fruitless[sid] = self.fruitless.get(sid, 0) + 1  # обнулится, как только агент начнёт работать
        await self.mgr.resume(sid, engine or wait["engine"], RESUME_PROMPT, note)

    async def _blocked_until(self, sid: str, engine: str) -> float | None:
        """Чат могли переключить на профиль, у которого лимит тоже исчерпан."""
        account = self.mgr.account_for(sid, engine)
        limits = await self.mgr.codex_limits.get(account) if engine == "codex" else self.mgr.limits_by.get(account.id)
        windows, now = (limits or {}).get("windows") or {}, time.time()
        return max((windows[key]["resetsAt"] for key in COMMON_WINDOWS if exhausted(windows.get(key), now)), default=None)

    async def tick(self) -> None:
        for sid, wait in list(self.items.items()):
            now = time.time()
            if wait["until"] > now or sid in self.mgr.running():
                continue
            try:
                if now - wait["until"] > MAX_OVERDUE:
                    self._drop(sid, OVERDUE_NOTE)
                    continue
                blocked = await self._blocked_until(sid, wait["engine"])
                if self.items.get(sid) is not wait:
                    continue  # пока проверяли лимит, пользователь продолжил сам
                if blocked:
                    wait["until"] = blocked + MARGIN
                    self._changed(sid)
                    continue
                await self.resume(sid)
                log.info("Чат %s: лимит обновился, работа продолжена", sid)
            except Exception:
                log.exception("Чат %s: не удалось продолжить после лимита", sid)
                self.cancel(sid)

    def start(self) -> None:
        self.task = asyncio.create_task(self._loop(), name="limit-waits")

    async def _loop(self) -> None:
        while True:
            await self.tick()
            await asyncio.sleep(TICK)

    async def shutdown(self) -> None:
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
