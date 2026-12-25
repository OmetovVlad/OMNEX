"""История чатов OMNEX для агентов: инструмент chats (MCP webapp_chats и API-инструмент Chats).

Диалоги пользователя хранятся не в папке проекта, а в OMNEX (`data/conversations/<sid>.json`),
поэтому агент не найдёт их обычным поиском по файлам. Этот модуль даёт read-only доступ
к чатам текущего проекта (папка/проект вызывающей сессии): список с фильтром по времени
обновления и чтение пользовательских и итоговых сообщений ассистентов.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sys
from datetime import date, datetime, time as dtime
from pathlib import Path

from .config import norm_path

SERVER = "webapp_chats"
TOOL = "chats"
API_TOOL = "Chats"
MAX_LIST = 200
MAX_READ = 200
MAX_MESSAGE_CHARS = 4000
MAX_TOTAL_CHARS = 60_000
ENGINE_NAME = {"claude": "Claude", "codex": "Codex", "api": "API"}


def _local_tz():
    return datetime.now().astimezone().tzinfo


def parse_time(value: object, *, end: bool = False) -> int | None:
    """ISO-дата/время (наивное — по местному времени ПК) → миллисекунды эпохи."""
    if value in (None, ""):
        return None
    text = str(value).strip()
    try:
        if len(text) == 10:  # только дата: начало или конец дня по местному времени
            day = date.fromisoformat(text)
            moment = datetime.combine(day, dtime.max if end else dtime.min, tzinfo=_local_tz())
        else:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=_local_tz())
    except ValueError:
        raise ValueError("Нужна дата ISO 8601, например 2026-12-25 или 2026-12-25T09:00") from None
    return int(moment.timestamp() * 1000)


def iso_time(value: int | float | None) -> str | None:
    if not value:
        return None
    return datetime.fromtimestamp(value / 1000, _local_tz()).isoformat(timespec="seconds")


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + "… [обрезано]"


def _preview(text: str, limit: int = 180) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


class ChatHistory:
    def __init__(self, mgr):
        self.mgr = mgr
        self.cfg = mgr.cfg
        self.secret = secrets.token_bytes(32)

    # --- доступ MCP-моста ---
    def token(self, sid: str) -> str:
        return hmac.new(self.secret, b"chat-history:" + sid.encode("utf-8"), hashlib.sha256).hexdigest()

    def authorized(self, sid: str, header: str) -> bool:
        return hmac.compare_digest(header.encode("utf-8"), f"Bearer {self.token(sid)}".encode("ascii"))

    def mcp_config(self, sid: str) -> dict:
        return {"type": "stdio", "command": sys.executable,
                "args": [str(Path(__file__).with_name("chat_history_mcp.py"))],
                "env": {"WEBAPP_CHATS_URL": f"http://127.0.0.1:{getattr(self.cfg, 'port', 8787)}/api/chats/agent",
                        "WEBAPP_CHATS_TOKEN": self.token(sid), "WEBAPP_CHATS_SID": sid}}

    # --- область видимости ---
    def _scope(self, sid: str):
        """(проект, папки, свой чат) для сессии агента."""
        mgr = self.mgr
        conversations = getattr(mgr, "conversations", None)
        own = None
        if conversations is not None:
            own = conversations.owners.get(sid) or conversations.chats.get(sid)
        data = own.data if own is not None else {}
        folder = data.get("folder") or data.get("cwd")
        project_id = data.get("projectId")
        if not folder:
            worker = getattr(mgr, "workers", {}).get(sid)
            if worker is not None:
                folder = getattr(worker, "cwd", None)
        if not folder:
            for name in ("codex", "api"):
                store = getattr(mgr, name, None)
                if store is None:
                    continue
                try:
                    stored = store.get(sid)
                except Exception:
                    stored = None
                if isinstance(stored, dict) and stored.get("cwd"):
                    folder = stored["cwd"]
                    project_id = project_id or stored.get("projectId")
                    break
        projects = getattr(mgr, "projects", None)
        project = None
        if projects is not None:
            if project_id:
                project = projects.get(project_id)
            if project is None and folder:
                project = projects.find_by_folder(folder)
        folders: list[str] = []
        if folder and not self._simple_workspace(folder):
            folders.append(folder)
        if project is not None:
            for item in projects.folders_of(project["id"]):
                if item and not any(norm_path(item) == norm_path(seen) for seen in folders):
                    folders.append(item)
            project_id = project["id"]
        return project, tuple(folders), own

    def _simple_workspace(self, folder: str) -> bool:
        """Рабочая папка простого чата (data/chats/<sid> или старый data/workspaces/<sid>)."""
        parent = Path(norm_path(folder)).parent
        return any(parent == Path(norm_path(str(self.cfg.data_dir / name))) for name in ("chats", "workspaces"))

    @staticmethod
    def _same_folder(first: str | None, second: str | None) -> bool:
        return bool(first and second and norm_path(first) == norm_path(second))

    def _in_scope(self, data: dict, folders: tuple[str, ...], project_id: str | None) -> bool:
        if data.get("deleted"):
            return False
        if project_id and data.get("projectId") == project_id:
            return True
        folder = data.get("folder") or data.get("cwd")
        return any(self._same_folder(folder, root) for root in folders)

    @staticmethod
    def _messages(chat) -> list[dict]:
        """Пользовательские и итоговые текстовые сообщения чата, без размышлений и инструментов."""
        out: list[dict] = []
        for item in chat.items:
            if item.get("cancelled") or item.get("pending"):
                continue
            kind = item.get("kind")
            if kind not in ("user", "text", "error"):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            message = {"role": "user" if kind == "user" else "assistant", "text": text}
            if kind == "error":
                message["role"] = "error"
            if item.get("engine"):
                message["engine"] = item["engine"]
            if item.get("model"):
                message["model"] = item["model"]
            out.append(message)
        return out

    # --- запрос инструмента ---
    def query(self, sid: str, args: dict | None = None) -> dict:
        args = args if isinstance(args, dict) else {}
        action = str(args.get("action") or "list").strip().lower()
        if action not in ("list", "read"):
            raise ValueError("action должен быть list или read")
        project, folders, own = self._scope(sid)
        conversations = getattr(self.mgr, "conversations", None)
        if conversations is None or not folders:
            return {"error": "Сессия не привязана к папке проекта — история чатов проекта недоступна"}
        project_id = project["id"] if project else None
        if action == "read":
            return self._read(conversations, own, folders, project_id, args)
        return self._list(conversations, own, folders, project_id, project, args)

    def _list(self, conversations, own, folders: tuple[str, ...], project_id: str | None,
              project: dict | None, args: dict) -> dict:
        since = parse_time(args.get("since"))
        until = parse_time(args.get("until"), end=True)
        query = str(args.get("query") or "").strip()
        needle = query.casefold()
        try:
            limit = int(args.get("limit") or 50)
        except (TypeError, ValueError):
            raise ValueError("limit должен быть числом") from None
        limit = max(1, min(MAX_LIST, limit))
        found = []
        for chat in list(conversations.chats.values()):  # запрос идёт в отдельном потоке
            if chat is own:
                continue
            data = chat.data
            if not self._in_scope(data, folders, project_id):
                continue
            updated = int(data.get("updated") or 0)
            if since is not None and updated < since:
                continue
            if until is not None and updated > until:
                continue
            messages = self._messages(chat)
            match = None
            if needle:
                title = str(data.get("title") or "")
                hit = next((m for m in messages if needle in m["text"].casefold()), None)
                if needle not in title.casefold() and hit is None:
                    continue
                if hit is not None:
                    text = hit["text"]
                    at = text.casefold().find(needle)
                    start = max(0, at - 80)
                    match = _preview(text[start:start + 240], 240)
            first_user = next((m["text"] for m in messages if m["role"] == "user"), "")
            last_assistant = next((m["text"] for m in reversed(messages) if m["role"] == "assistant"), "")
            entry = {
                "id": chat.sid,
                "title": str(data.get("title") or "Без названия"),
                "updated": iso_time(updated),
                "created": iso_time(data.get("created")),
                "engine": data.get("engine") or "claude",
                "messages": len(messages),
                "first_user": _preview(first_user),
                "last_assistant": _preview(last_assistant, 300),
            }
            if match:
                entry["match"] = match
            found.append((updated, entry))
        found.sort(key=lambda row: row[0], reverse=True)
        total = len(found)
        chats = [entry for _, entry in found[:limit]]
        return {
            "project": project["name"] if project else None,
            "folders": list(folders),
            "period": {"since": iso_time(since), "until": iso_time(until)},
            "total": total,
            "shown": len(chats),
            "truncated": total > len(chats),
            "chats": chats,
            "note": "Чаты OMNEX по этому проекту; updated — время последнего изменения чата по местному времени. "
                    "Для содержания вызови action=read с chat_id.",
        }

    def _read(self, conversations, own, folders: tuple[str, ...], project_id: str | None, args: dict) -> dict:
        chat_id = args.get("chat_id") or args.get("id") or args.get("sid")
        if not isinstance(chat_id, str) or not chat_id.strip():
            raise ValueError("Нужен chat_id из action=list")
        chat = conversations.chats.get(chat_id.strip())
        if chat is None or chat is own or not self._in_scope(chat.data, folders, project_id):
            raise ValueError("Чат не найден в истории этого проекта")
        messages = self._messages(chat)
        total = len(messages)
        try:
            limit = int(args.get("limit") or 60)
        except (TypeError, ValueError):
            raise ValueError("limit должен быть числом") from None
        limit = max(1, min(MAX_READ, limit))
        offset = args.get("offset")
        if offset in (None, ""):
            start = max(0, total - limit)  # по умолчанию — последние сообщения, они обычно про текущий период
        else:
            try:
                start = max(0, min(total, int(offset)))
            except (TypeError, ValueError):
                raise ValueError("offset должен быть числом") from None
        shown = []
        used = 0
        next_offset = start
        for index in range(start, min(total, start + limit)):
            message = messages[index]
            text = _clip(message["text"], MAX_MESSAGE_CHARS)
            if shown and used + len(text) > MAX_TOTAL_CHARS:
                break
            entry = {**message, "text": text, "index": index}
            if len(message["text"]) > MAX_MESSAGE_CHARS:
                entry["truncated"] = True
            shown.append(entry)
            used += len(text)
            next_offset = index + 1
        data = chat.data
        return {
            "id": chat.sid,
            "title": str(data.get("title") or "Без названия"),
            "updated": iso_time(data.get("updated")),
            "created": iso_time(data.get("created")),
            "engine": data.get("engine") or "claude",
            "total_messages": total,
            "first_index": start,
            "shown": len(shown),
            "has_more": next_offset < total,
            "next_offset": next_offset if next_offset < total else None,
            "messages": shown,
        }


def dumps(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False)
