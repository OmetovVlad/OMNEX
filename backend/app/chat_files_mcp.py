"""Stdio MCP bridge: the agent sends files to the user's WebApp chat. No dependencies."""

import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if __package__:
    from .delegation_mcp import main
else:
    from delegation_mcp import main

INSTRUCTIONS = (
    "send_files puts files right into the user's chat: images are shown inline, video and audio get a player, "
    "other files get a download card. When the user asks you to send, show, give or attach a picture, screenshot, "
    "photo, chart, document, video, archive or any other file, call send_files with its absolute path instead of "
    "only telling where the file is saved. If the picture does not exist yet (screenshot, chart, rendered page), "
    "save it to a file first, then send it.")

TOOL = {"name": "send_files", "description": (
    "Send files to the user in this chat as attachments. Images (PNG, JPEG, GIF, WebP, BMP) appear inline, "
    "video (MP4, WebM, MOV) and audio (MP3, WAV, OGG, M4A, FLAC) get a player, other files a card with a download "
    "button. Use it whenever the user asks to send, show, give or attach a picture, screenshot, photo, chart, "
    "document, video, archive or any other file, and when the requested result of a task is a file. "
    "Pass absolute paths of existing files; they are copied, so later edits or deletion do not change what the "
    "user received. Up to 10 files, 50 MB each. Do not repeat the paths in your reply; a short comment is enough."),
    "inputSchema": {"type": "object", "properties": {
        "paths": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 10,
                  "description": "Absolute paths of the files, in display order"},
        "caption": {"type": "string", "maxLength": 2000,
                    "description": "Optional short caption shown with the files (Markdown)"},
    }, "required": ["paths"], "additionalProperties": False},
    # Claude Code otherwise defers MCP tools behind tool search; the model then may call this one
    # without its schema (seen: {"files": "[...]"}). The schema is small, keep it always loaded.
    "_meta": {"anthropic/alwaysLoad": True}}

ALIASES = ("paths", "files", "file_paths", "path", "file_path", "file")


def paths_of(args):
    """paths as given, tolerating a single path, a JSON-encoded list and common parameter aliases."""
    value = next((args[key] for key in ALIASES if args.get(key)), None)
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                return json.loads(text)
            except ValueError:
                pass
        return [text]
    return value


def handle(message):
    method = message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "webapp-chat", "version": "1.0.0"}, "instructions": INSTRUCTIONS}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "ping":
        return {}
    if method in ("resources/list", "prompts/list", "resources/templates/list"):
        empty_lists = {"resources/list": "resources", "prompts/list": "prompts", "resources/templates/list": "resourceTemplates"}
        return {empty_lists[method]: []}
    if method == "tools/call":
        if params.get("name") != "send_files":
            raise ValueError("Unknown tool")
        args = params.get("arguments") or {}
        body = {"sid": os.environ["WEBAPP_CHAT_SID"], "paths": paths_of(args), "caption": args.get("caption")}
        request = Request(os.environ["WEBAPP_CHAT_URL"], json.dumps(body).encode("utf-8"), {
            "Authorization": "Bearer " + os.environ["WEBAPP_CHAT_TOKEN"], "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=120) as response:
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
                "isError": bool(result.get("error"))}
    raise ValueError("Method not found")


if __name__ == "__main__":
    main(handle)
