import asyncio
import json
import threading
from io import BytesIO
from unittest.mock import AsyncMock, Mock
from urllib.error import HTTPError

import pytest

from app.integrations import providers


def response(payload):
    stream = BytesIO(json.dumps(payload).encode())
    stream.headers = {"Content-Type": "application/json"}
    return stream


def events(*frames):
    data = ": comment\n\nevent: update\ndata: invalid\n\n"
    data += "".join("data: " + json.dumps(row) + "\r\n\r\n" for row in frames)
    stream = BytesIO((data + "data: [DONE]\n").encode())
    stream.headers = {"Content-Type": "text/event-stream"}
    return stream


@pytest.fixture
def urlopen(monkeypatch):
    open_request = Mock()
    monkeypatch.setattr(providers.urllib.request, "urlopen", open_request)
    return open_request


def test_catalog_fallback_and_metadata(urlopen):
    urlopen.side_effect = [
        response({"data": []}),
        response(
            [
                {
                    "id": "one",
                    "name": "One",
                    "architecture": {"input_modalities": ["image"]},
                    "limit": {"context": 1024},
                },
                {"id": "one"},
                None,
                {},
                {"id": "two", "capabilities": {"vision": False}, "context_length": -1},
            ]
        ),
    ]
    models = providers.fetch_models("https://example.invalid/v2/", "token")
    assert [row["value"] for row in models] == ["one", "two"]
    assert models[0]["vision"] and models[0]["context"] == 1024
    assert models[1]["vision"] is False and models[1]["context"] is None
    original, retry = [call.args[0] for call in urlopen.call_args_list]
    assert original.full_url == retry.full_url == "https://example.invalid/v2/models"
    assert original.has_header("Anthropic-version") and not retry.has_header("Anthropic-version")
    assert retry.get_header("Authorization") == "Bearer token"


def step(protocol):
    emitted = []
    calls = []
    result = providers.stream_step(
        protocol,
        "https://example.invalid",
        "token",
        "model",
        "system",
        [{"role": "user", "content": "Hello"}],
        [],
        0,
        [{"name": "lookup", "description": "Find", "parameters": {"type": "object"}}],
        threading.Event(),
        lambda kind, value: emitted.append((kind, value)),
        calls,
    )
    assert calls[0].response.closed
    return result, emitted


def test_openai_stream_joins_tool_arguments_and_counts_cache_once(urlopen):
    first = {"index": 0, "id": "call", "function": {"name": "lookup", "arguments": '{"id":'}}
    last = {"index": 0, "function": {"arguments": "42}"}}
    urlopen.return_value = events(
        {"choices": [{"delta": {"reasoning_content": "think", "content": "Hi", "tool_calls": [first]}}]},
        {"choices": [{"delta": {"content": "!", "tool_calls": [last]}, "finish_reason": "length"}]},
        {
            "usage": {
                "prompt_tokens": 12,
                "completion_tokens": 3,
                "prompt_tokens_details": {"cached_tokens": 5},
            }
        },
    )
    result, emitted = step("openai")
    assert emitted == [("thinking", "think"), ("text", "Hi"), ("text", "!")]
    assert result == {
        "text": "Hi!",
        "reasoning": "think",
        "truncated": True,
        "tool_calls": [{"id": "call", "name": "lookup", "input": {"id": 42}}],
        "usage": {"input_tokens": 7, "output_tokens": 3, "cache_read_input_tokens": 5},
    }
    request = urlopen.call_args.args[0]
    assert request.full_url == "https://example.invalid/v1/chat/completions"
    payload = json.loads(request.data)
    assert payload["stream_options"] == {"include_usage": True}
    assert payload["tools"][0]["function"]["name"] == "lookup"


def test_anthropic_stream_joins_content_blocks(urlopen):
    urlopen.return_value = events(
        {"type": "message_start", "message": {"usage": {"input_tokens": 8}}},
        {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "think"}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi"}},
        {
            "type": "content_block_start",
            "index": 2,
            "content_block": {"type": "tool_use", "id": "c", "name": "lookup"},
        },
        {
            "type": "content_block_delta",
            "index": 2,
            "delta": {"type": "input_json_delta", "partial_json": '{"q":'},
        },
        {
            "type": "content_block_delta",
            "index": 2,
            "delta": {"type": "input_json_delta", "partial_json": '"x"}'},
        },
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 2}},
    )
    result, emitted = step("anthropic")
    assert emitted == [("thinking", "think"), ("text", "Hi")]
    assert result["tool_calls"] == [{"id": "c", "name": "lookup", "input": {"q": "x"}}]
    assert result["usage"] == {"input_tokens": 8, "output_tokens": 2}
    assert not result["truncated"]
    request = urlopen.call_args.args[0]
    assert request.full_url == "https://example.invalid/v1/messages"
    assert json.loads(request.data)["tools"][0]["input_schema"] == {"type": "object"}


@pytest.mark.parametrize("protocol", ["openai", "anthropic"])
def test_non_streaming_response_and_in_stream_error(urlopen, protocol):
    if protocol == "openai":
        message = {
            "content": [{"type": "text", "text": "answer"}],
            "tool_calls": [{"id": "tool", "function": {"name": "lookup", "arguments": "{}"}}],
        }
        body = {"choices": [{"message": message, "finish_reason": "length"}]}
    else:
        body = {
            "content": [
                {"type": "text", "text": "answer"},
                {"type": "tool_use", "id": "tool", "name": "lookup"},
            ],
            "stop_reason": "max_tokens",
        }
    urlopen.return_value = response(body)
    result, emitted = step(protocol)
    assert result["truncated"] and emitted == [("text", "answer")]
    assert result["tool_calls"] == [{"id": "tool", "name": "lookup", "input": {}}]
    urlopen.return_value = events({"type": "error", "error": {"message": "busy"}})
    with pytest.raises(providers.ApiError) as error:
        step(protocol)
    assert error.value.message == "busy"


def test_http_error_is_translated(urlopen):
    urlopen.side_effect = HTTPError(
        "https://example.invalid",
        403,
        "forbidden",
        {},
        BytesIO(b'{"error":{"message":"Denied","action":"Retry"}}'),
    )
    with pytest.raises(providers.ApiError) as error:
        providers.fetch_models("https://example.invalid", "token")
    assert error.value.status == 403 and error.value.message == "Denied Retry"
    assert urlopen.call_count == 1


def test_complete_text_retries_only_on_protocol_mismatch(monkeypatch):
    client = AsyncMock()
    client.__aenter__.return_value = client
    monkeypatch.setattr(providers.httpx2, "AsyncClient", Mock(return_value=client))
    response = Mock(is_success=True)
    response.json.return_value = {
        "content": [{"type": "thinking", "text": "skip"}, {"type": "text", "text": "answer"}]
    }
    client.post.side_effect = [
        Mock(is_success=False, status_code=404, text="unsupported_endpoint"),
        response,
        Mock(is_success=False, status_code=401, text="unauthorized"),
    ]

    def complete():
        return asyncio.run(
            providers.complete_text("openai", "https://example.invalid", "token", "m", "system", "question")
        )

    assert complete() == "answer"
    assert [c.args[0] for c in client.post.await_args_list] == [
        "https://example.invalid/v1/chat/completions",
        "https://example.invalid/v1/messages",
    ]
    with pytest.raises(providers.ApiError) as error:
        complete()
    assert error.value.status == 401 and client.post.await_count == 3
