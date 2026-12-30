import json
from io import BytesIO
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from app.integrations import mcp_registry


def test_catalog_filters_inactive_and_preserves_cursor(client, monkeypatch):
    official = "io.modelcontextprotocol.registry/official"
    response = {
        "servers": [
            {"server": {"name": status}, "_meta": {official: {"status": status}}}
            for status in ("active", "deprecated")
        ],
        "metadata": {"nextCursor": "next"},
    }
    fetch = Mock(return_value=BytesIO(json.dumps(response).encode()))
    monkeypatch.setattr(mcp_registry, "urlopen", fetch)
    url = "/api/v1/codex/mcp/catalog"
    assert client.get(url, params={"q": "a"}).status_code == 400
    fetch.assert_not_called()
    page = client.get(url, params={"q": "  abc  ", "cursor": "x+/="})
    assert page.json() == {"servers": [{"name": "active"}], "nextCursor": "next"}
    query = parse_qs(urlsplit(fetch.call_args.args[0].full_url).query)
    assert query["search"] == ["abc"] and query["cursor"] == ["x+/="]
    fetch.side_effect = TimeoutError()
    assert client.get(url).status_code == 502
