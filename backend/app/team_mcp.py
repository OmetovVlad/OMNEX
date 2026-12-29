"""Мост MCP (stdio) для инструментов ведущего режима оркестратора: поручения исполнителям и их отчёты."""

import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen

try:
    from .delegation_mcp import main
except ImportError:  # запуск файлом, как его стартует CLI
    from delegation_mcp import main

TOOLS = [
    {"name": "assign", "description": "Дать поручения исполнителям и дождаться отчётов. Исполнители работают в папке "
     "проекта и не видят переписку. Поручения из одного вызова выполняются параллельно, поэтому не должны "
     "пересекаться по файлам.",
     "inputSchema": {"type": "object", "properties": {"tasks": {"type": "array", "minItems": 1, "maxItems": 8, "items": {
         "type": "object", "properties": {
             "title": {"type": "string", "maxLength": 120, "description": "Коротко, что сделать"},
             "prompt": {"type": "string", "description": "Полное поручение: цель, файлы и места в них, принятые решения, "
                                                         "чего не трогать, как проверить, что вернуть"},
             "worker": {"type": "string", "description": "id исполнителя из прошлого ответа, чтобы вернуть ему работу "
                                                         "на доработку"},
             "model": {"type": "string", "description": "Другая модель — только если обычная не справилась"},
         }, "required": ["title", "prompt"], "additionalProperties": False}}},
         "required": ["tasks"], "additionalProperties": False}},
    {"name": "wait", "description": "Дождаться исполнителей, которые ещё работали, когда assign вернул ответ.",
     "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}},
]


def handle(message):
    method = message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2024-11-05"), "capabilities": {"tools": {}},
                "serverInfo": {"name": "webapp-team", "version": "1.0.0"}}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "ping":
        return {}
    if method in ("resources/list", "prompts/list", "resources/templates/list"):
        empty_lists = {"resources/list": "resources", "prompts/list": "prompts", "resources/templates/list": "resourceTemplates"}
        return {empty_lists[method]: []}
    if method == "tools/call":
        action = params.get("name")
        if action not in ("assign", "wait"):
            raise ValueError("Неизвестный инструмент")
        body = {**(params.get("arguments") or {}), "sid": os.environ["WEBAPP_TEAM_SID"], "action": action}
        request = Request(os.environ["WEBAPP_TEAM_URL"], json.dumps(body).encode("utf-8"), {
            "Authorization": "Bearer " + os.environ["WEBAPP_TEAM_TOKEN"], "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=1700) as response:
                result = json.load(response)
        except HTTPError as exc:
            with exc:
                try:
                    result = {"error": json.load(exc).get("detail") or f"HTTP {exc.code}"}
                except ValueError:
                    result = {"error": f"HTTP {exc.code}"}
        except OSError:
            result = {"error": "Связь с OMNEX прервалась. Проверь состояние исполнителей инструментом wait, "
                               "не раздавай те же поручения заново."}
        return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                "isError": bool(result.get("error"))}
    raise ValueError("Method not found")


if __name__ == "__main__":
    main(handle)
