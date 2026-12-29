import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.core.exceptions import InvalidInput, UpstreamFailure

REGISTRY = "https://registry.modelcontextprotocol.io/v0.1/servers"


def catalog(search: str = "", cursor: str = "") -> dict:
    params = {"version": "latest", "limit": "30"}
    if search.strip():
        if len(search.strip()) < 3:
            raise InvalidInput("Введите минимум 3 символа")
        params["search"] = search.strip()
    if cursor:
        params["cursor"] = cursor
    try:
        request = Request(REGISTRY + "?" + urlencode(params), headers={"User-Agent": "Claude-Web-MCP/1.0"})
        with urlopen(request, timeout=15) as response:
            data = json.load(response)
        servers = [
            row["server"]
            for row in data["servers"]
            if row.get("_meta", {}).get("io.modelcontextprotocol.registry/official", {}).get("status")
            == "active"
        ]
        return {"servers": servers, "nextCursor": data.get("metadata", {}).get("nextCursor")}
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, KeyError, TypeError, AttributeError):
        raise UpstreamFailure("Каталог MCP недоступен. Повторите поиск позже.") from None
