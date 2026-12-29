"""OpenAI-compatible and Anthropic-compatible HTTP clients."""

from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable

import httpx2

USER_AGENT = "claude-web"
MAX_OUTPUT = 32_000
_VERSION = re.compile(r"^v\d+[\w.-]*$")


class ApiError(RuntimeError):
    def __init__(self, status: int, body: str):
        self.status, self.body = status, body
        super().__init__(f"HTTP {status}: {body[:500]}")

    @property
    def message(self) -> str:
        try:
            data = json.loads(self.body)
        except ValueError:
            return self.body.strip()[:500] or f"HTTP {self.status}"
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            text = err.get("message") or err.get("title") or err.get("type") or ""
            hint = err.get("action")
            return f"{text} {hint}".strip() if hint and hint not in text else text
        if isinstance(err, str):
            return err
        return (
            (data.get("message") or data.get("detail") or self.body)[:500]
            if isinstance(data, dict)
            else self.body[:500]
        )

    def _text(self) -> str:
        return self.body.lower()

    @property
    def wrong_endpoint(self) -> bool:
        text = self._text()
        return self.status in (400, 404, 405) and (
            "endpoint" in text or "not supported for this" in text or "unsupported_endpoint" in text
        )

    @property
    def no_tools(self) -> bool:
        text = self._text()
        return (
            self.status in (400, 422)
            and ("tool" in text or "function" in text)
            and ("support" in text or "поддерж" in text or "not allowed" in text)
        )

    @property
    def bad_max_tokens(self) -> bool:
        text = self._text()
        return self.status in (400, 422) and "max_tokens" in text

    @property
    def no_vision(self) -> bool:
        text = self._text()
        return self.status == 400 and ("vision" in text or "image" in text)


def normalize_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url.startswith(("https://", "http://")):
        raise ValueError("Адрес API должен начинаться с https://")
    return url


def api_root(base_url: str) -> str:
    """https://tooken.club → https://tooken.club/v1; адрес с версией в конце не меняется."""
    url = base_url.rstrip("/")
    last = url.rsplit("/", 1)[-1]
    return url if _VERSION.match(last) or last == "openai" else url + "/v1"


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "x-api-key": token,
        "User-Agent": USER_AGENT,
        "anthropic-version": "2023-06-01",
    }


def _modalities(m: dict) -> list[str] | None:
    for value in (
        m.get("input_modalities"),
        (m.get("modalities") or {}).get("input") if isinstance(m.get("modalities"), dict) else None,
        (m.get("architecture") or {}).get("input_modalities")
        if isinstance(m.get("architecture"), dict)
        else None,
    ):
        if isinstance(value, list):
            return [str(v) for v in value]
    return None


def _context(m: dict) -> int | None:
    for value in (
        m.get("context_length"),
        m.get("context_window"),
        m.get("max_context_length"),
        (m.get("limit") or {}).get("context") if isinstance(m.get("limit"), dict) else None,
        (m.get("top_provider") or {}).get("context_length")
        if isinstance(m.get("top_provider"), dict)
        else None,
    ):
        if isinstance(value, int) and value > 0:
            return value
    return None


def fetch_models(base_url: str, token: str) -> list[dict]:
    """Проверяет ключ и возвращает модели провайдера (GET …/v1/models)."""

    def get(headers: dict[str, str]):
        req = urllib.request.Request(api_root(base_url) + "/models", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                data = json.load(response)
        except urllib.error.HTTPError as exc:
            raise ApiError(exc.code, exc.read(4000).decode("utf-8", "replace")) from None
        return data.get("data") if isinstance(data, dict) else data

    rows = get(_headers(token))
    if not rows:
        # Некоторые провайдеры (NVIDIA) на заголовок anthropic-version отдают пустой
        # список в формате Anthropic; без него — обычный OpenAI-список.
        rows = get({"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT})
    models, seen = [], set()
    for m in rows or []:
        if not isinstance(m, dict) or not m.get("id") or m["id"] in seen:
            continue
        seen.add(m["id"])
        modalities = _modalities(m)
        caps = m.get("capabilities") if isinstance(m.get("capabilities"), dict) else {}
        vision = (
            ("image" in modalities)
            if modalities is not None
            else caps.get("vision", m.get("supports_vision"))
        )
        models.append(
            {
                "value": m["id"],
                "displayName": m.get("display_name") or m.get("name") or m["id"],
                "description": m.get("owned_by") or "",
                "vision": vision if isinstance(vision, bool) else None,
                "context": _context(m),
            }
        )
    return models


def protocol_for(model: str) -> str:
    return "anthropic" if model.lower().startswith("claude") else "openai"


# --- хранилище истории агента ---
# --- потоковые запросы (выполняются в отдельном потоке) ---
class StreamCall:
    def __init__(self, url: str, token: str, payload: dict, cancel: threading.Event, timeout: float = 600):
        self.url, self.token, self.payload, self.cancel, self.timeout = url, token, payload, cancel, timeout
        self.response = None

    def lines(self):
        req = urllib.request.Request(
            self.url,
            data=json.dumps(self.payload, ensure_ascii=False).encode("utf-8"),
            method="POST",
            headers={
                **_headers(self.token),
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            },
        )
        try:
            self.response = urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            raise ApiError(exc.code, exc.read(8000).decode("utf-8", "replace")) from None
        with self.response as response:
            kind = response.headers.get("Content-Type") or ""
            if "json" in kind and "stream" not in kind:
                # Провайдер проигнорировал stream=true и вернул ответ целиком.
                yield "json", json.load(response)
                return
            event = ""
            while not self.cancel.is_set():
                try:
                    raw = response.readline()
                except (OSError, ValueError, AttributeError):
                    if self.cancel.is_set():
                        break  # соединение закрыто кнопкой «Стоп»
                    raise
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        yield event, json.loads(data)
                    except ValueError:
                        continue
                elif not line:
                    event = ""

    def close(self) -> None:
        try:
            if self.response is not None:
                self.response.close()
        except Exception:
            pass


def _parse_args(raw: str) -> dict:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {"value": value}
    except ValueError:
        return {"_invalid_json": raw[:2000]}


# История хранится в нейтральном виде:
#   {"role": "user", "content": str}
#   {"role": "assistant", "content": str, "reasoning": str?, "tool_calls": [{"id", "name", "input"}]?}
#   {"role": "tool", "tool_call_id": str, "name": str, "content": str, "is_error": bool}
def openai_messages(system: str, messages: list[dict], images: list[dict], turn_start: int) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}]
    for i, m in enumerate(messages):
        if m["role"] == "user":
            imgs = images if i == turn_start else []
            content = (
                m["content"]
                if not imgs
                else [{"type": "text", "text": m["content"]}]
                + [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{im['media_type']};base64,{im['data']}"},
                    }
                    for im in imgs
                ]
            )
            out.append({"role": "user", "content": content})
        elif m["role"] == "assistant":
            msg: dict = {"role": "assistant", "content": m.get("content") or ""}
            if m.get("tool_calls"):
                msg["tool_calls"] = [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": json.dumps(c["input"], ensure_ascii=False),
                        },
                    }
                    for c in m["tool_calls"]
                ]
                if m.get("reasoning") and i >= turn_start:
                    msg["reasoning_content"] = m[
                        "reasoning"
                    ]  # DeepSeek требует его внутри цикла инструментов
            out.append(msg)
        elif m["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
    return out


def anthropic_messages(messages: list[dict], images: list[dict], turn_start: int) -> list[dict]:
    out: list[dict] = []

    def push(role: str, blocks: list[dict]) -> None:
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})

    for i, m in enumerate(messages):
        if m["role"] == "user":
            imgs = images if i == turn_start else []
            push(
                "user",
                [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": im["media_type"], "data": im["data"]},
                    }
                    for im in imgs
                ]
                + [{"type": "text", "text": m["content"] or "(пусто)"}],
            )
        elif m["role"] == "assistant":
            blocks = [{"type": "text", "text": m["content"]}] if m.get("content") else []
            blocks += [
                {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["input"]}
                for c in m.get("tool_calls") or []
            ]
            push("assistant", blocks or [{"type": "text", "text": "(нет ответа)"}])
        elif m["role"] == "tool":
            push(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": m["tool_call_id"],
                        "content": m["content"],
                        **({"is_error": True} if m.get("is_error") else {}),
                    }
                ],
            )
    return out


def stream_step(
    protocol: str,
    base_url: str,
    token: str,
    model: str,
    system: str,
    messages: list[dict],
    images: list[dict],
    turn_start: int,
    tools: list[dict] | None,
    cancel: threading.Event,
    emit: Callable[[str, Any], None],
    calls: list,
    max_tokens: int | None = MAX_OUTPUT,
    timeout: float = 600,
) -> dict:
    """Один запрос к модели. emit("text"|"thinking", дельта).
    Возвращает {"text", "reasoning", "tool_calls", "usage", "truncated"};
    truncated — ответ оборван лимитом длины вывода (finish_reason=length / stop_reason=max_tokens)."""
    root = api_root(base_url)
    usage: dict[str, int] = {}
    text, reasoning = [], []
    tool_calls: dict[int, dict] = {}
    finish = [""]

    def out_text(kind: str, delta: str) -> None:
        if delta:
            (text if kind == "text" else reasoning).append(delta)
            emit(kind, delta)

    if protocol == "anthropic":
        payload = {
            "model": model,
            "max_tokens": max_tokens or MAX_OUTPUT,
            "stream": True,
            "system": system,
            "messages": anthropic_messages(messages, images, turn_start),
        }
        if tools:
            payload["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
                for t in tools
            ]
        call = StreamCall(root + "/messages", token, payload, cancel, timeout)
        calls.append(call)
        for event, data in call.lines():
            if event == "json":
                for n, block in enumerate(data.get("content") or []):
                    if block.get("type") in ("text", "thinking"):
                        out_text(block["type"], block.get("text") or block.get("thinking") or "")
                    elif block.get("type") == "tool_use":
                        tool_calls[n] = {
                            "id": block["id"],
                            "name": block["name"],
                            "input": block.get("input") or {},
                        }
                u = data.get("usage") or {}
                usage.update(input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0))
                finish[0] = data.get("stop_reason") or ""
                break
            kind = data.get("type")
            if kind == "message_start":
                u = (data.get("message") or {}).get("usage") or {}
                usage.update({k: v for k, v in u.items() if isinstance(v, int)})
            elif kind == "content_block_start":
                block = data.get("content_block") or {}
                if block.get("type") == "tool_use":
                    tool_calls[data.get("index", 0)] = {
                        "id": block.get("id"),
                        "name": block.get("name"),
                        "raw": "",
                    }
            elif kind == "content_block_delta":
                d = data.get("delta") or {}
                if d.get("type") == "text_delta":
                    out_text("text", d.get("text", ""))
                elif d.get("type") == "thinking_delta":
                    out_text("thinking", d.get("thinking", ""))
                elif d.get("type") == "input_json_delta" and data.get("index", 0) in tool_calls:
                    tool_calls[data.get("index", 0)]["raw"] += d.get("partial_json", "")
            elif kind == "message_delta":
                u = data.get("usage") or {}
                usage.update({k: v for k, v in u.items() if isinstance(v, int)})
                finish[0] = (data.get("delta") or {}).get("stop_reason") or finish[0]
            elif kind == "error":
                raise ApiError(500, json.dumps({"error": data.get("error") or {}}, ensure_ascii=False))
    else:
        payload = {
            "model": model,
            "stream": True,
            "stream_options": {"include_usage": True},
            "messages": openai_messages(system, messages, images, turn_start),
        }
        if max_tokens:
            # Без явного лимита провайдеры подставляют свой (у tooken.club/DeepSeek — 4096 токенов),
            # и длинное рассуждение обрывается, не дойдя ни до ответа, ни до вызова инструмента.
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
        call = StreamCall(root + "/chat/completions", token, payload, cancel, timeout)
        calls.append(call)
        for event, data in call.lines():
            if event == "json":
                msg = (data.get("choices") or [{}])[0].get("message") or {}
                out_text("thinking", msg.get("reasoning_content") or msg.get("reasoning") or "")
                content = msg.get("content") or ""
                if isinstance(content, list):
                    content = "".join(x.get("text", "") for x in content if isinstance(x, dict))
                out_text("text", content)
                for n, c in enumerate(msg.get("tool_calls") or []):
                    fn = c.get("function") or {}
                    tool_calls[n] = {
                        "id": c.get("id"),
                        "name": fn.get("name"),
                        "raw": fn.get("arguments") or "",
                    }
                u = data.get("usage") or {}
                usage.update(
                    input_tokens=u.get("prompt_tokens", 0), output_tokens=u.get("completion_tokens", 0)
                )
                finish[0] = (data.get("choices") or [{}])[0].get("finish_reason") or ""
                break
            if data.get("error"):
                raise ApiError(500, json.dumps(data, ensure_ascii=False))
            for choice in data.get("choices") or []:
                if choice.get("finish_reason"):
                    finish[0] = choice["finish_reason"]
                d = choice.get("delta") or {}
                r = d.get("reasoning_content") or d.get("reasoning")
                if isinstance(r, str):
                    out_text("thinking", r)
                if isinstance(d.get("content"), str):
                    out_text("text", d["content"])
                for c in d.get("tool_calls") or []:
                    slot = tool_calls.setdefault(
                        c.get("index", len(tool_calls)), {"id": None, "name": "", "raw": ""}
                    )
                    fn = c.get("function") or {}
                    slot["id"] = c.get("id") or slot["id"]
                    if fn.get("name") and not slot["name"]:
                        slot["name"] = fn["name"]
                    slot["raw"] += fn.get("arguments") or ""
            u = data.get("usage")
            if isinstance(u, dict):
                usage.update(
                    input_tokens=u.get("prompt_tokens", 0), output_tokens=u.get("completion_tokens", 0)
                )
                details = u.get("prompt_tokens_details")
                cached = details.get("cached_tokens") if isinstance(details, dict) else None
                if cached:
                    usage["cache_read_input_tokens"] = cached
                    usage["input_tokens"] = max(0, usage["input_tokens"] - cached)
    calls_out = []
    for _, c in sorted(tool_calls.items()):
        if not c.get("name"):
            continue
        calls_out.append(
            {
                "id": c.get("id") or f"call_{uuid.uuid4().hex[:24]}",
                "name": c["name"],
                "input": c["input"] if "input" in c else _parse_args(c.get("raw", "")),
            }
        )
    return {
        "text": "".join(text),
        "reasoning": "".join(reasoning),
        "tool_calls": calls_out,
        "usage": usage,
        "truncated": finish[0] in ("length", "max_tokens"),
    }


async def complete_text(
    protocol: str,
    base_url: str,
    token: str,
    model: str,
    system: str,
    prompt: str,
    *,
    max_tokens: int = 128,
    timeout: float = 20,
) -> str:
    """Одноразовый текстовый запрос. При отмене клиент закрывает соединение до выхода."""
    root = api_root(base_url)
    messages = [{"role": "user", "content": prompt}]
    other = "openai" if protocol == "anthropic" else "anthropic"
    async with httpx2.AsyncClient(headers=_headers(token), timeout=timeout) as client:
        for proto in (protocol, other):
            payload = {"model": model, "max_tokens": max_tokens, "messages": messages}
            if proto == "anthropic":
                url = root + "/messages"
                payload["system"] = system
            else:
                url = root + "/chat/completions"
                payload["messages"] = openai_messages(system, messages, [], 0)
            response = await client.post(url, json=payload)
            if not response.is_success:
                error = ApiError(response.status_code, response.text[:8000])
                if proto == protocol and error.wrong_endpoint:
                    continue
                raise error
            data = response.json()
            if proto == "anthropic":
                content = data.get("content") or []
            else:
                msg = (data.get("choices") or [{}])[0].get("message") or {}
                content = msg.get("content") or ""
            if isinstance(content, str):
                return content
            return "".join(block.get("text", "") for block in content if block.get("type") == "text")
