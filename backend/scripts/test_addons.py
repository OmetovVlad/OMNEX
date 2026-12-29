import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError



from app.core.exceptions import AppError
from app.api.exception_handlers import STATUS_CODES
from app.services import addons, marketplace

COMMIT = "c" * 40
LINEAR = {
    "schema_version": 2, "type": "addon", "name": "Linear", "description": "Задачи Linear", "version": "1.0.0",
    "settings": [{"key": "api_key", "label": "API key", "secret": True, "required": True},
                 {"key": "team", "label": "Команда"}],
    "network": [{"origin": "https://api.linear.app", "headers": {"Authorization": "{{api_key}}"}}],
    "mcp": [{"name": "linear", "url": "https://mcp.linear.app/mcp", "headers": {"Authorization": "Bearer {{api_key}}"}}],
    "panel": {"title": "Linear", "entry": "dist/index.html", "icon": "icon.svg", "images": ["https://public.linear.app"]},
}
HTML = "<!doctype html><html><head><title>x</title></head><body><script>1</script></body></html>"
SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M0 0h16v16z"/></svg>'


class Response(BytesIO):
    def __init__(self, body: bytes, status: int = 200, headers: dict | None = None):
        super().__init__(body)
        self.status = status
        self.headers = headers or {"Content-Type": "application/json", "Set-Cookie": "a=b"}


class ManifestTests(unittest.TestCase):
    def parse(self, manifest):
        return marketplace.parse_manifest(json.dumps(manifest).encode())

    def test_linear_manifest_is_valid(self):
        manifest = self.parse(LINEAR)
        self.assertEqual(manifest.schema_version, 2)
        self.assertEqual(manifest.panel.entry, "dist/index.html")

    def test_rejects_unsafe_declarations(self):
        invalid = [
            {**LINEAR, "network": [{"origin": "http://api.linear.app"}]},
            {**LINEAR, "network": [{"origin": "https://api.linear.app/graphql"}]},
            {**LINEAR, "network": [{"origin": "https://api.linear.app", "headers": {"Authorization": "{{token}}"}}]},
            {**LINEAR, "network": [{"origin": "https://api.linear.app", "headers": {"Cookie": "x"}}]},
            {**LINEAR, "mcp": [{"name": "webapp_browser", "url": "https://mcp.linear.app/mcp"}]},
            {**LINEAR, "panel": {**LINEAR["panel"], "entry": "../secret.html"}},
            {**LINEAR, "panel": {**LINEAR["panel"], "entry": "dist/../../x"}},
            {**LINEAR, "panel": {**LINEAR["panel"], "icon": ".hidden/icon.svg"}},
            {**LINEAR, "settings": [*LINEAR["settings"], LINEAR["settings"][0]]},
            {**{k: v for k, v in LINEAR.items() if k not in ("panel", "mcp")}},
            {**LINEAR, "script": "x.js"},
        ]
        for manifest in invalid:
            with self.subTest(manifest=manifest), self.assertRaises(ValueError):
                self.parse(manifest)

    def test_package_pins_v2_to_head_commit(self):
        raw = json.dumps(LINEAR).encode()
        file = {"sha": "a" * 40, "type": "file", "encoding": "base64", "size": len(raw),
                "content": __import__("base64").b64encode(raw).decode()}

        def fake(path, params=None, limit=0):
            return {"sha": COMMIT} if path.endswith("/commits/HEAD") else file
        with patch.object(marketplace, "_github_json", side_effect=fake) as fetch:
            result = marketplace.package("Author", "linear", "addon")
        self.assertEqual(result["commit"], COMMIT)
        self.assertEqual(fetch.call_args_list[-1].args, ("/repos/Author/linear/contents/omnex.json", {"ref": COMMIT}))


class AddonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        addons.configure(Path(self.tmp.name))
        manifest = marketplace.parse_manifest(json.dumps(LINEAR).encode())
        files = {"dist/index.html": HTML.encode(), "icon.svg": SVG.encode()}
        with patch.object(marketplace, "read_manifest", return_value=("a" * 40, manifest)), \
                patch.object(marketplace, "github_raw", side_effect=lambda repo, path, ref, limit: files[path]):
            self.installed = addons.install(addons.InstallIn(repo="Author/Linear", commit=COMMIT))

    def test_install_stores_commit_and_icon_without_secrets(self):
        self.assertEqual(self.installed["commit"], COMMIT)
        self.assertTrue(self.installed["icon"].startswith("data:image/svg+xml;base64,"))
        self.assertFalse(self.installed["settings"]["configured"])
        self.assertEqual(addons.mcp_servers(), [])

    def test_secret_is_write_only_and_enables_mcp(self):
        before = addons.generation
        result = addons.save_settings("author", "linear", addons.SettingsIn(values={"api_key": "lin_api_secret", "team": "ENG"}))
        self.assertGreater(addons.generation, before)
        self.assertEqual(result["settings"], {"configured": True, "values": {"team": "ENG"}, "secrets": {"api_key": True}, "mcp": True})
        self.assertNotIn("lin_api_secret", json.dumps(addons.installed()))
        self.assertEqual(addons.claude_mcp(), {"linear": {"type": "http", "url": "https://mcp.linear.app/mcp",
                                                          "headers": {"Authorization": "Bearer lin_api_secret"}}})
        args, env = addons.codex_mcp()
        self.assertNotIn("lin_api_secret", " ".join(args))
        self.assertIn('mcp_servers.linear.env_http_headers={"Authorization" = "OMNEX_ADDON_MCP_0_0"}', args)
        self.assertEqual(env, {"OMNEX_ADDON_MCP_0_0": "Bearer lin_api_secret"})
        addons.save_settings("author", "linear", addons.SettingsIn(mcp=False))
        self.assertEqual(addons.mcp_servers(), [])
        with self.assertRaises(AppError):
            addons.save_settings("author", "linear", addons.SettingsIn(values={"other": "x"}))

    def test_panel_gets_csp_before_addon_content(self):
        html = addons.panel("Author", "Linear")["html"]
        self.assertTrue(html.startswith('<!doctype html><meta http-equiv="Content-Security-Policy"'))
        self.assertIn("connect-src 'none'", html)
        self.assertIn("img-src data: blob: https://public.linear.app;", html)

    def test_proxy_only_reaches_declared_origin_and_injects_key(self):
        body = addons.FetchIn(url="https://api.linear.app/graphql", method="POST", body="{}",
                              headers={"Authorization": "stolen", "Content-Type": "application/json", "Cookie": "x"})
        with self.assertRaises(AppError) as error:
            addons.proxy("Author", "Linear", body)
        self.assertEqual(STATUS_CODES[type(error.exception)], 428)
        addons.save_settings("Author", "Linear", addons.SettingsIn(values={"api_key": "lin_api_secret"}))
        with patch.object(addons._http, "open", return_value=Response(b'{"data":1}')) as fetch:
            result = addons.proxy("Author", "Linear", body)
        request = fetch.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "lin_api_secret")
        self.assertIsNone(request.get_header("Cookie"))
        self.assertEqual(result, {"status": 200, "headers": {"content-type": "application/json"}, "body": '{"data":1}'})
        for url in ("https://evil.test/graphql", "http://api.linear.app/graphql", "https://api.linear.app.evil.test/",
                    "https://user@api.linear.app/", "https://api.linear.app:444/"):
            with self.subTest(url=url), patch.object(addons._http, "open") as fetch, self.assertRaises(AppError) as error:
                addons.proxy("Author", "Linear", addons.FetchIn(url=url))
            self.assertEqual(STATUS_CODES[type(error.exception)], 403)
            fetch.assert_not_called()

    def test_proxy_returns_upstream_errors_and_binary(self):
        addons.save_settings("Author", "Linear", addons.SettingsIn(values={"api_key": "k"}))
        error = HTTPError("https://api.linear.app/graphql", 401, "Unauthorized", {"Content-Type": "application/json"}, BytesIO(b"{}"))
        with patch.object(addons._http, "open", side_effect=error):
            self.assertEqual(addons.proxy("Author", "Linear", addons.FetchIn(url="https://api.linear.app/graphql"))["status"], 401)
        with patch.object(addons._http, "open", return_value=Response(b"\x89PNG")):
            result = addons.proxy("Author", "Linear", addons.FetchIn.model_validate({"url": "https://api.linear.app/x", "as": "base64"}))
        self.assertEqual(result["body"], "iVBORw==")

    def test_storage_and_remove(self):
        addons.put_storage("Author", "Linear", addons.StorageIn(data={"view": "mine"}))
        self.assertEqual(addons.get_storage("Author", "Linear"), {"view": "mine"})
        with self.assertRaises(AppError):
            addons.put_storage("Author", "Linear", addons.StorageIn(data={"x": "y" * 70000}))
        addons.save_settings("Author", "Linear", addons.SettingsIn(values={"api_key": "k"}))
        addons.remove("Author", "Linear")
        self.assertEqual(addons.installed(), [])
        self.assertEqual(addons.mcp_servers(), [])
        self.assertEqual(list((Path(self.tmp.name) / "addons" / "assets").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
