"""Stdio MCP bridge: агент читает историю чатов OMNEX по текущему проекту. No dependencies."""

import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if __package__:
    from .delegation_mcp import main
else:
    from delegation_mcp import main

INSTRUCTIONS = (
    "The user's chats (диалоги) with agents in this project are stored in OMNEX, not in the project "
    "folder. When the user asks to check, search, summarize or report on dialogs/conversations/chats "
    "of this project, call the chats tool: action=list finds chats updated in the requested period "
    "(since/until in ISO 8601, local PC time; a date like 2026-12-25 means the whole day), and "
    "action=read returns the user and assistant messages of one chat by chat_id. Do not look for "
    "chat logs in project files — they are not there.")

TOOL = {"name": "chats", "description": (
    "Read OMNEX chat history (диалоги пользователя с агентами) of the current project. Chat history "
    "lives in OMNEX, not in project files. action=list: find project chats by updated time (since/until "
    "ISO 8601, naive local time; a date means whole local day) and optional query substring; returns id, "
    "title, updated, engine, message count and previews. action=read: get one chat's user and assistant "
    "messages by chat_id (thinking and tool calls are omitted); by default returns the latest messages, "
    "use offset to read earlier ones. Use it whenever the user mentions dialogs, chats, conversations "
    "or asks to summarize work discussed in chats."),
    "inputSchema": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["list", "read"], "default": "list",
                   "description": "list — найти чаты проекта; read — прочитать сообщения одного чата"},
        "since": {"type": "string", "description": "Начало периода, ISO 8601 по местному времени (например 2026-12-25)"},
        "until": {"type": "string", "description": "Конец периода, ISO 8601 по местному времени"},
        "query": {"type": "string", "description": "Подстрока для поиска по названию и сообщениям (list)"},
        "chat_id": {"type": "string", "description": "id чата из action=list (read)"},
        "limit": {"type": "integer", "description": "Сколько чатов (list) или сообщений (read) вернуть"},
        "offset": {"type": "integer", "description": "С какого сообщения начать чтение (read, по умолчанию — последние)"},
    }, "additionalProperties": False},
    # Claude Code иначе прячет MCP-инструменты за tool search; схема небольшая, пусть всегда загружена.
    "_meta": {"anthropic/alwaysLoad": True}}

KEYS = ("action", "since", "until", "query", "chat_id", "id", "sid", "limit", "offset")


def handle(message):
    method = message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "webapp-chats", "version": "1.0.0"}, "instructions": INSTRUCTIONS}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "ping":
        return {}
    if method in ("resources/list", "prompts/list", "resources/templates/list"):
        empty_lists = {"resources/list": "resources", "prompts/list": "prompts", "resources/templates/list": "resourceTemplates"}
        return {empty_lists[method]: []}
    if method == "tools/call":
        if params.get("name") != "chats":
            raise ValueError("Unknown tool")
        args = params.get("arguments") or {}
        body = {key: args[key] for key in KEYS if key in args}
        body["sid"] = os.environ["WEBAPP_CHATS_SID"]
        request = Request(os.environ["WEBAPP_CHATS_URL"], json.dumps(body).encode("utf-8"), {
            "Authorization": "Bearer " + os.environ["WEBAPP_CHATS_TOKEN"], "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=60) as response:
                result = json.load(response)
        except HTTPError as exc:
            with exc:
                try:
                    result = {"error": json.load(exc).get("detail") or f"HTTP {exc.code}"}
                except ValueError:
                    result = {"error": f"HTTP {exc.code}"}
        except OSError as exc:
            result = {"error": f"WebApp is unreachable: {exc}"}
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                "isError": bool(isinstance(result, dict) and result.get("error"))}
    raise ValueError("Method not found")


if __name__ == "__main__":
    main(handle)
