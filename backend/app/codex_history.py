"""Локальная история Codex. Список читается из метаданных, лента — при открытии чата."""

from __future__ import annotations

import itertools
import json
import os
import uuid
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
    for block in content:
        if not isinstance(block, dict):
            continue
        kind, text = block.get("type"), block.get("text")
        if kind in ("text", "input_text") and isinstance(text, str) and text.strip():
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


def _message(record: dict) -> tuple[int, dict | None]:
    """Версии Codex сохраняют реплики в разных видах. Событие интерфейса приоритетнее сырых данных модели."""
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return 0, None
    kind = payload.get("type")
    if record.get("type") == "event_msg":
        if kind == "item_completed" and isinstance(item := payload.get("item"), dict):
            if item.get("type") == "UserMessage":
                return 2, _user(item.get("content"))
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
        if kind == "agent_message" and isinstance(text := payload.get("message"), str) and text.strip():
            return 1, {"kind": "text", "text": text}
    elif record.get("type") == "response_item" and kind == "message":
        content = payload.get("content")
        if payload.get("role") == "user":
            return 0, _user(content, skip_context=True)
        if payload.get("role") == "assistant" and isinstance(content, list):
            text = "".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
            if text.strip():
                return 0, {"kind": "text", "text": text}
    return 0, None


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
        remaining_media = MAX_MEDIA

        def finish_turn():
            nonlocal remaining_media
            # В одном ходе одна реплика может встречаться в сыром логе и событиях интерфейса.
            rank = {kind: max((score for score, item in turn if item["kind"] == kind), default=0)
                    for kind in ("user", "text")}
            for score, item in turn:
                if score < rank.get(item["kind"], 0):
                    continue
                if item["kind"] == "user":
                    media = []
                    for url in item["media"]:
                        if len(url) <= remaining_media:
                            media.append(url)
                            remaining_media -= len(url)
                    item["media"] = media
                items.append(item)
            turn.clear()

        try:
            for index, record in enumerate(_records(self.path)):
                payload = record.get("payload")
                if isinstance(payload, dict) and isinstance(thread := payload.get("thread_id"), str) and thread != self.id:
                    continue
                if (record.get("type") == "event_msg" and isinstance(payload, dict)
                        and payload.get("type") in ("task_complete", "turn_aborted")):
                    finish_turn()
                    continue
                score, item = _message(record)
                if item:
                    turn.append((score, {**item, "id": f"native-{index}"}))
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
