"""Локальная история Codex. Список читается из метаданных, лента — при открытии чата."""

from __future__ import annotations

import itertools
import json
import os
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .codex_agents import convert_item
from .history import MAX_MEDIA


def _records(path: Path):
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                record = json.loads(line)
            except ValueError:
                continue  # включая недописанную строку активного чата
            if isinstance(record, dict):
                yield record


def _time_ms(value) -> int | None:
    if isinstance(value, int) and 0 < value < 10**11:
        return value * 1000  # task_started.started_at — Unix-время в секундах
    if not isinstance(value, str):
        return None
    try:
        return int(datetime.fromisoformat(value).timestamp() * 1000)
    except (ValueError, OSError, OverflowError):
        return None


def _user(content, *, skip_context: bool = False) -> dict | None:
    if isinstance(content, str):
        content = [{"type": "text", "text": content}]
    if not isinstance(content, list):
        return None
    texts, media, images = [], [], 0
    for index, block in enumerate(content):
        if not isinstance(block, dict):
            continue
        kind, text = block.get("type"), block.get("text")
        if kind in ("text", "input_text") and isinstance(text, str) and text.strip():
            # В сырой записи Codex обрамляет input_image двумя текстовыми блоками.
            if skip_context and (text == "</image>" or (text.startswith("<image ") and text.endswith(">"))):
                adjacent = index - 1 if text == "</image>" else index + 1
                neighbor = content[adjacent] if 0 <= adjacent < len(content) else None
                if isinstance(neighbor, dict) and neighbor.get("type") == "input_image":
                    continue
            if not skip_context or not text.lstrip().startswith(
                ("<environment_context>", "<user_instructions>", "# AGENTS.md instructions")
            ):
                texts.append(text)
        elif kind in ("input_image", "image", "local_image", "localImage"):
            images += 1
            url = block.get("image_url") or block.get("url")
            if isinstance(url, str) and url.startswith(("data:image/png;base64,", "data:image/jpeg;base64,",
                                                        "data:image/webp;base64,", "data:image/gif;base64,")) and len(url) <= MAX_MEDIA:
                media.append(url)
    if not texts and not images:
        return None
    return {"kind": "user", "text": "\n\n".join(texts), "images": images, "media": media}


def _assistant(content) -> dict | None:
    if isinstance(content, list):
        content = "".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    if isinstance(content, str) and content.strip():
        return {"kind": "text", "text": content}
    return None


def _message(record: dict) -> tuple[int, dict | None]:
    """Версии Codex сохраняют реплики в разных видах. Событие интерфейса приоритетнее сырых данных модели."""
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return 0, None
    kind = payload.get("type")
    if record.get("type") == "event_msg":
        if kind == "item_completed" and isinstance(item := payload.get("item"), dict):
            if item.get("type") in ("UserMessage", "userMessage"):
                return 2, _user(item.get("content"))
            if item.get("type") in ("AgentMessage", "agentMessage"):
                return 2, _assistant(item.get("content") or item.get("text"))
            if item.get("type") == "SubAgentActivity":
                return 2, None  # дерево субагентов подгружается отдельно
            try:
                return 2, convert_item(item)
            except (TypeError, ValueError, AttributeError):
                return 2, None
        if kind == "user_message":
            content = [{"type": "text", "text": payload.get("message")}]
            if isinstance(images := payload.get("images"), list):
                content.extend({"type": "image", "url": url} for url in images)
            if isinstance(images := payload.get("local_images"), list):
                content.extend({"type": "local_image"} for _ in images)
            return 1, _user(content)
        if kind == "agent_message":
            return 1, _assistant(payload.get("message"))
        if kind == "task_complete":
            return -1, _assistant(payload.get("last_agent_message"))
    elif record.get("type") == "response_item" and kind == "message":
        content = payload.get("content")
        if payload.get("role") == "user":
            return 0, _user(content, skip_context=True)
        if payload.get("role") == "assistant":
            return 0, _assistant(content)
    return 0, None


def _turn_items(turn: list[tuple[int, str | None, dict]]):
    # Когда есть общий id, это две версии одного ответа, даже если его текст
    # изменился. Учитываем такие пары до сопоставления одинаковых фраз по порядку.
    completed = {mid: item["text"].strip() for score, mid, item in turn if score == 2 and mid and item["kind"] == "text"}
    counts = Counter()
    raw_copies = set()
    for score, mid, item in turn:
        if score == 0 and mid in completed:
            counts[0, ("text", completed[mid])] += 1
            raw_copies.add(item["text"].strip())

    # Остальные копии различаем по тексту и номеру повтора в каждом источнике.
    best = {}
    for score, mid, item in turn:
        if item["kind"] not in ("user", "text"):
            continue
        if score == 0 and mid in completed:
            continue
        key = (item["kind"], item["text"].strip())
        if score == -1 and key[1] in raw_copies:
            continue  # last_agent_message может повторить уже заменённую сырую версию
        counts[score, key] += 1
        occurrence = (key, counts[score, key])
        if occurrence not in best or score > best[occurrence][0]:
            best[occurrence] = (score, item["id"])
    selected = {iid for _, iid in best.values()}
    for _, _, item in turn:
        if item["kind"] not in ("user", "text") or item["id"] in selected:
            yield item


@dataclass(frozen=True)
class NativeCodexSession:
    path: Path
    id: str
    cwd: str
    title: str
    created: int
    updated: int

    def summary(self) -> dict:
        return {"id": self.id, "thread": self.id, "cwd": self.cwd, "title": self.title,
                "created": self.created, "updated": self.updated}

    def read(self) -> dict:
        items = []
        turn = []
        turn_id = None
        started = None
        remaining_media = MAX_MEDIA

        def finish_turn():
            nonlocal remaining_media, started, turn_id
            for item in _turn_items(turn):
                if turn_id:
                    item["turnId"] = turn_id
                if started and item["kind"] == "text":
                    item["timestamp"] = started
                if item["kind"] == "user":
                    media = []
                    for url in item["media"]:
                        if len(url) <= remaining_media:
                            media.append(url)
                            remaining_media -= len(url)
                    item["media"] = media
                items.append(item)
            turn.clear()
            started = turn_id = None

        try:
            for index, record in enumerate(_records(self.path)):
                payload = record.get("payload")
                if not isinstance(payload, dict):
                    continue
                if isinstance(thread := payload.get("thread_id"), str) and thread != self.id:
                    continue
                event = payload.get("type") if record.get("type") == "event_msg" else None
                tid = payload.get("turn_id")
                if event == "task_started" or (turn_id and isinstance(tid, str) and tid != turn_id):
                    finish_turn()
                if isinstance(tid, str):
                    turn_id = tid
                if event == "task_started":
                    started = _time_ms(payload.get("started_at")) or _time_ms(record.get("timestamp"))
                if event == "task_complete":
                    started = started or _time_ms(payload.get("started_at"))
                score, item = _message(record)
                if item:
                    mid = None
                    if item["kind"] == "text":
                        source = payload["item"] if event == "item_completed" else payload
                        if isinstance(source.get("id"), str):
                            mid = source["id"]
                        at = payload.get("started_at_ms")
                        if not isinstance(at, int) or not 0 < at < 10**14:
                            at = _time_ms(record.get("timestamp"))
                        if at:
                            item["timestamp"] = at
                    turn.append((score, mid, {**item, "id": f"native-{index}"}))
                if event in ("task_complete", "turn_aborted"):
                    finish_turn()
        except OSError:
            return {**self.summary(), "items": []}
        finish_turn()
        return {**self.summary(), "items": items}


def scan(home: Path, allowed=lambda _cwd: True) -> list[NativeCodexSession]:
    titles = {}
    try:
        for row in _records(home / "session_index.jsonl"):
            sid, title = row.get("id"), row.get("thread_name")
            if isinstance(sid, str) and isinstance(title, str) and title.strip():
                titles[sid] = title.strip()
    except OSError:
        pass

    sessions = []
    for path in (home / "sessions").rglob("rollout-*.jsonl"):
        try:
            with path.open(encoding="utf-8") as stream:
                header = json.loads(stream.readline())
            if not isinstance(header, dict) or header.get("type") != "session_meta":
                continue
            meta = header.get("payload")
            if not isinstance(meta, dict):
                continue
            sid, cwd, source = meta.get("id"), meta.get("cwd"), meta.get("source")
            if not isinstance(sid, str) or str(uuid.UUID(sid)) != sid or not path.stem.endswith(sid):
                continue
            if source in ("exec", "subagent") or meta.get("originator") == "claude_web":
                continue
            if isinstance(source, dict) and "subagent" in source:
                continue
            if not isinstance(cwd, str) or not os.path.isabs(cwd) or not allowed(cwd):
                continue
            title = titles.get(sid)
            # Пустые технические сессии не засоряют список. Заголовок из индекса сохраняет имя из Codex.
            for record in itertools.islice(_records(path), 128):
                _, item = _message(record)
                if item and item["kind"] == "user":
                    title = title or item["text"].strip()[:120] or "Чат с вложением"
                    break
            if not title:
                continue
            updated = int(path.stat().st_mtime * 1000)
            created = _time_ms(meta.get("timestamp")) or updated
            sessions.append(NativeCodexSession(path, sid, cwd, title[:200], created, updated))
        except (OSError, ValueError):
            continue
    return sessions
