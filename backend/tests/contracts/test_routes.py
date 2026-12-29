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
