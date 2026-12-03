"""Stdio MCP bridge for the WebApp's project delegation tools."""

import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

TOOLS = [
    {"name": "list_workers", "description": "List the executor profiles configured by the user for this project. "
     "Use this before delegating a scoped investigation to another account, model, or engine.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "delegate", "description": "Assign one bounded task to a configured executor and wait for its result. "
     "For an authorized editing task, a worktree executor can return a patch. Pass only the context needed, "
     "then verify the findings or review the patch before applying it as part of the user's task.",
     "inputSchema": {"type": "object", "properties": {
         "worker": {"type": "string", "description": "Name returned by list_workers", "maxLength": 60},
         "title": {"type": "string", "maxLength": 120},
         "task": {"type": "string", "description": "Task, relevant paths, and expected result", "maxLength": 8000},
         "edit": {"type": "boolean", "description": "Request a patch from a worktree-enabled executor", "default": False},
     }, "required": ["worker", "task"], "additionalProperties": False}},
]


def handle(message):
    method = message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "webapp-delegation", "version": "1.0.0"},
                "instructions": "When delegation can save work, use list_workers and delegate for a bounded task. "
                                "If the user names an executor, use that configured profile."}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "ping":
        return {}
    if method in ("resources/list", "prompts/list", "resources/templates/list"):
        empty_lists = {"resources/list": "resources", "prompts/list": "prompts", "resources/templates/list": "resourceTemplates"}
        return {empty_lists[method]: []}
    if method == "tools/call":
        action = params.get("name")
        if action not in ("list_workers", "delegate"):
            raise ValueError("Неизвестный инструмент")
        body = {**(params.get("arguments") or {}), "sid": os.environ["WEBAPP_DELEGATION_SID"], "action": action}
        request = Request(os.environ["WEBAPP_DELEGATION_URL"], json.dumps(body).encode("utf-8"), {
            "Authorization": "Bearer " + os.environ["WEBAPP_DELEGATION_TOKEN"], "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=250) as response:
                result = json.load(response)
        except HTTPError as exc:
            with exc:
                try:
                    result = {"error": json.load(exc).get("detail") or f"HTTP {exc.code}"}
                except ValueError:
                    result = {"error": f"HTTP {exc.code}"}
        except OSError:
            result = {"error": "Связь с диспетчером прервалась. Повторите вызов с тем же поручением."}
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                "isError": bool(result.get("error") or result.get("status") in ("failed", "stopped"))}
    raise ValueError("Method not found")


def main(handler=handle):
    for line in sys.stdin.buffer:
        message = None
        try:
            message = json.loads(line)
            if not isinstance(message, dict) or "id" not in message:
                continue
            data = {"result": handler(message)}
        except Exception as exc:
            data = {"error": {"code": -32603, "message": str(exc)}}
        result = {"jsonrpc": "2.0", "id": message.get("id") if isinstance(message, dict) else None, **data}
        sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
