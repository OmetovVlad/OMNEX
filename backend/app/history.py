"""Преобразование истории сессии Claude Code в элементы интерфейса.

Элементы (общие для истории и живого потока):
  user       {id, text, images}
  text       {id, text, streaming?}
  thinking   {id, text, streaming?}
  tool       {id, name, input, result: {text, is_error} | None}
  permission {id, token, tool, input, title, reason, can_always, state}
  result     {id, duration_ms, num_turns, is_error, usage}
  note       {id, text}
  error      {id, text}
"""

from __future__ import annotations

from typing import Any

MAX_RESULT = 30_000
MAX_MEDIA = 15_000_000  # суммарный объём картинок в одном снимке истории
SKIP_PREFIXES = ("<system-reminder>", "<command-", "<local-command", "<task-notification>")


def result_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        text = content
    else:
        parts = []
        for b in content:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                parts.append(b.get("text", ""))
            elif b.get("type") == "image":
                parts.append("[изображение]")
        text = "\n".join(parts)
    if len(text) > MAX_RESULT:
        text = text[:MAX_RESULT] + f"\n… обрезано, всего {len(text)} символов"
    return text


def user_item(uid: str, blocks: list[dict], budget: list[int] | None = None) -> dict | None:
    texts, images, media = [], 0, []
    for b in blocks:
        t = b.get("type")
        if t == "text":
            s = b.get("text", "")
            if s.strip() and not s.lstrip().startswith(SKIP_PREFIXES):
                texts.append(s)
        elif t == "image":
            images += 1
            src = b.get("source") or {}
            data = src.get("data")
            if src.get("type") == "base64" and data and budget is not None and budget[0] >= len(data):
                budget[0] -= len(data)
                media.append(f"data:{src.get('media_type', 'image/png')};base64,{data}")
    if not texts and not images:
        return None
    text = "\n\n".join(texts)
    if text.startswith("[Request interrupted"):
        return {"kind": "note", "id": uid, "text": "Прервано пользователем"}
    if text.startswith("This session is being continued from a previous conversation"):
        return {"kind": "note", "id": uid, "text": "Контекст сжат — дальше Claude опирается на краткий пересказ разговора"}
    return {"kind": "user", "id": uid, "text": text, "images": images, "media": media}


def convert(messages: list) -> list[dict]:
    items: list[dict] = []
    tools: dict[str, dict] = {}
    budget = [MAX_MEDIA]
    for m in messages:
        if m.parent_tool_use_id:  # сабагенты не показываем
            continue
        msg = m.message or {}
        content = msg.get("content")
        if m.type == "user":
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else (content or [])
            for b in blocks:
                if b.get("type") == "tool_result":
                    tool = tools.get(b.get("tool_use_id"))
                    if tool is not None:
                        tool["result"] = {"text": result_text(b.get("content")), "is_error": bool(b.get("is_error"))}
            item = user_item(m.uuid, blocks, budget)
            if item:
                items.append(item)
        else:
            for i, b in enumerate(content or []):
                t = b.get("type")
                if t == "text" and b.get("text", "").strip():
                    items.append({"kind": "text", "id": f"{m.uuid}:{i}", "text": b["text"]})
                elif t == "thinking" and b.get("thinking", "").strip():
                    items.append({"kind": "thinking", "id": f"{m.uuid}:{i}", "text": b["thinking"]})
                elif t == "tool_use":
                    tool = {"kind": "tool", "id": b["id"], "name": b.get("name", "?"),
                            "input": b.get("input") or {}, "result": None}
                    tools[b["id"]] = tool
                    items.append(tool)
    return items
