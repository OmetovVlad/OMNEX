import json
from collections import OrderedDict
from io import BytesIO
from unittest.mock import Mock

from app.services import addons, marketplace, theme_assets

COMMIT = "a" * 40
BASE = {"schema_version": 2, "name": "Test", "description": "Example package", "version": "1.0.0"}


def test_addon_install_permissions_storage_and_removal(client, monkeypatch, tmp_path):
    monkeypatch.setattr(addons, "_root", tmp_path / "addons")
    monkeypatch.setattr(addons, "on_change", Mock())
    data = {
        **BASE,
        "type": "addon",
        "panel": {"title": "Test", "entry": "panel.html"},
        "settings": [{"key": "token", "label": "Token", "secret": True, "required": True}],
        "network": [{"origin": "https://service.invalid", "headers": {"Authorization": "Bearer {{token}}"}}],
    }
    manifest = marketplace.parse_manifest(json.dumps(data).encode())
    monkeypatch.setattr(marketplace, "read_manifest", Mock(return_value=("rev", manifest)))
    monkeypatch.setattr(marketplace, "github_raw", Mock(return_value=b"<html><body>Panel</body></html>"))
    url = "/api/addons"
    item = url + "/test/demo"
    assert client.post(url, json={"repo": "test/demo", "commit": COMMIT}).status_code == 200
    assert client.get(url).json()[0]["repo"] == "test/demo"
    panel = client.get(item + "/panel").json()["html"]
    assert "Panel" in panel and "connect-src 'none'" in panel
    response = BytesIO(b"ok")
    response.status = 200
    response.headers = {"Content-Type": "text/plain", "Set-Cookie": "secret"}
    fetch = Mock(return_value=response)
    monkeypatch.setattr(addons._http, "open", fetch)
    request = {"url": "https://service.invalid/data", "headers": {"Authorization": "overridden"}}
    assert client.post(item + "/fetch", json={"url": "https://other.invalid"}).status_code == 403
    assert client.post(item + "/fetch", json=request).status_code == 428
    fetch.assert_not_called()
    saved = client.put(item + "/settings", json={"values": {"token": "private-key"}})
    assert saved.status_code == 200 and "private-key" not in saved.text
    assert "private-key" not in client.get(url).text
    result = client.post(item + "/fetch", json=request).json()
    assert result["body"] == "ok" and "Set-Cookie" not in result["headers"]
    assert fetch.call_args.args[0].get_header("Authorization") == "Bearer private-key"
    storage = item + "/storage"
    assert client.put(storage, json={"data": {"page": 2}}).status_code == 200
    assert client.put(storage, json={"data": {"value": "x" * 65536}}).status_code == 413
    assert client.get(storage).json() == {"page": 2}
    assert client.delete(item).status_code == 200
    assert client.get(item + "/panel").status_code == 404
    assert client.get(url).json() == []


def test_marketplace_preview_and_catalog(client, monkeypatch):
    monkeypatch.setattr(marketplace, "_previews", OrderedDict())
    monkeypatch.setattr(marketplace, "_catalog", marketplace._catalog.__wrapped__)
    monkeypatch.setattr(
        marketplace,
        "_github_json",
        Mock(return_value={"total_count": 1, "items": [{"private": True, "full_name": "hidden/demo"}]}),
    )
    url = "/api/marketplace"
    assert client.get(url + "/catalog?kind=theme").json() == {"items": [], "more": False}
    png = b"\x89PNG\r\n\x1a\n"
    raw = Mock(return_value=png)
    monkeypatch.setattr(marketplace, "raw_file", raw)
    preview = url + "/preview/test/demo"
    assert client.get(preview, params={"path": "../one.png"}).status_code == 400
    for _ in range(2):
        result = client.get(preview, params={"path": "one.png", "ref": COMMIT})
        assert result.content == png and result.headers["content-type"] == "image/png"
        assert result.headers["x-content-type-options"] == "nosniff"
    raw.assert_called_once()


def test_theme_font_cache(client, tmp_path, monkeypatch):
    monkeypatch.setattr(theme_assets, "_root", tmp_path / "fonts")
    data = {**BASE, "type": "theme", "base": "dark", "fonts": {"mono": {"file": "mono.woff2"}}}
    manifest = marketplace.parse_manifest(json.dumps(data).encode())
    monkeypatch.setattr(marketplace, "read_manifest", Mock(return_value=("rev", manifest)))
    monkeypatch.setattr(marketplace, "head_commit", lambda repo: COMMIT)
    raw = Mock(return_value=b"wOF2test")
    monkeypatch.setattr(marketplace, "github_raw", raw)
    package = client.get("/api/marketplace/package/test/demo?kind=theme").json()
    assert package["commit"] == COMMIT
    restored = client.post("/api/marketplace/theme-assets/test/demo", json={"commit": COMMIT})
    assert restored.json() == package["assets"] == {"icons": {}, "fonts": ["mono"]}
    raw.assert_called_once()
    url = f"/api/theme-assets/test/demo/{COMMIT}/"
    font = client.get(url + "mono.woff2")
    assert font.content == b"wOF2test" and font.headers["content-type"] == "font/woff2"
    assert client.get(url + "sans.woff2").status_code == 404
