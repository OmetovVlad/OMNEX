import json
from pathlib import Path

from app.main import app


def test_legacy_http_routes():
    expected = Path(__file__).with_name("http.txt").read_text().splitlines()
    actual = sorted(
        f"{method.upper()} {path}"
        for path, operations in app.openapi()["paths"].items()
        if not path.startswith("/api/v1/")
        for method in operations
    )
    assert actual == expected


def test_v1_matches_client_http_contract():
    from fastapi import FastAPI

    from app.api.router.v1.router import router

    schema = FastAPI()
    schema.include_router(router, prefix="/api/v1")
    internal = {
        "/api/chat/agent",
        "/api/chats/agent",
        "/api/browser/agent",
        "/api/delegation/agent",
        "/api/team/agent",
    }
    original = {p: methods for p, methods in app.openapi()["paths"].items() if p not in internal}
    actual = {p.replace("/api/v1/", "/api/"): methods for p, methods in schema.openapi()["paths"].items()}
    assert actual.keys() == original.keys()
    for path, methods in original.items():
        assert actual[path].keys() == methods.keys()
        for method, operation in methods.items():
            for field in ("parameters", "requestBody", "responses"):
                # FastAPI derives response titles from the full route path.
                value = json.dumps(actual[path][method].get(field)).replace(" Api V1 ", " Api ")
                assert json.loads(value) == operation.get(field), (path, method, field)


def test_websocket_routes():
    from app.api.websocket import router

    assert {route.path for route in router.routes if hasattr(route, "path")} == {
        "/api/ws",
        "/api/browser/ws",
        "/api/terminal/ws",
        "/api/terminal/telegram/ws",
    }
