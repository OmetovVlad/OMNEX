import base64
import json
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException

from app import marketplace


ADDON = {
    "schema_version": 1, "type": "addon", "name": "Тест", "description": "Шаблон для чата", "version": "1.0.0",
    "actions": [{"label": "План", "text": "Составь короткий план."}],
}
COLORS = {
    "bg": "#10121a", "side": "#0c0e15", "surface": "#181c28", "surface2": "#23293a", "line": "#3f475e",
    "fg": "#f2f4ff", "muted": "#a9b5d3", "faint": "#8892b2", "accent": "#cad4ff", "accent-hi": "#e4e9ff",
    "on-accent": "#161b2a",
}
THEME = {
    "schema_version": 1, "type": "theme", "name": "Сумерки", "description": "Холодные тона", "version": "1.0.0",
    "base": "dark", "colors": COLORS,
}


def github_file(manifest):
    raw = json.dumps(manifest, ensure_ascii=False).encode()
    return {"sha": "a" * 40, "type": "file", "encoding": "base64", "size": len(raw),
            "content": base64.encodebytes(raw).decode()}


class MarketplaceTests(unittest.TestCase):
    def test_catalog_filters_and_caches_public_repository_metadata(self):
        marketplace._catalog.cache_clear()
        self.addCleanup(marketplace._catalog.cache_clear)
        data = {"total_count": 26, "items": [
            {"full_name": "Author/Night", "private": False, "description": "Night theme", "html_url": "https://example.test/"},
            {"full_name": "Author/Hidden", "private": True},
            {"full_name": "Author/..", "private": False},
        ]}
        with patch.object(marketplace.github, "open", return_value=BytesIO(json.dumps(data).encode())) as fetch:
            expected = {"items": [{"repo": "Author/Night", "description": "Night theme"}], "more": True}
            self.assertEqual(marketplace._catalog("theme", 1, 0), expected)
            self.assertEqual(marketplace._catalog("theme", 1, 0), expected)
        fetch.assert_called_once()
        url = urlsplit(fetch.call_args.args[0].full_url)
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "api.github.com", "/search/repositories"))
        self.assertEqual(parse_qs(url.query)["q"], ["topic:omnex-theme is:public archived:false fork:false"])

    def test_both_package_types_round_trip_with_revision(self):
        for manifest in (THEME, ADDON):
            with self.subTest(kind=manifest["type"]), patch.object(marketplace, "_github_json", return_value=github_file(manifest)) as fetch:
                result = marketplace.package("Author", "Sample", manifest["type"])
                self.assertEqual(result, {"repo": "Author/Sample", "revision": "a" * 40, "manifest": manifest})
                fetch.assert_called_once_with("/repos/Author/Sample/contents/omnex.json", limit=64 * 1024)

    def test_only_declarative_content_and_readable_colors_are_accepted(self):
        invalid = [
            ("addon", {**ADDON, "script": "plugin.js"}),
            ("addon", {**ADDON, "actions": [{"label": "Shell", "command": "demo"}]}),
            ("addon", {**ADDON, "schema_version": 3}),
            ("addon", {**ADDON, "schema_version": 2, "actions": []}),
            ("addon", {**ADDON, "actions": []}),
            ("addon", THEME),
            ("theme", {**THEME, "colors": {**COLORS, "bg": "url(example.test)"}}),
            ("theme", {**THEME, "colors": {**COLORS, "fg": COLORS["bg"]}}),
        ]
        for kind, manifest in invalid:
            with self.subTest(kind=kind, manifest=manifest), patch.object(marketplace, "_github_json", return_value=github_file(manifest)):
                with self.assertRaises(HTTPException) as error:
                    marketplace.package("Author", "Sample", kind)
                self.assertEqual(error.exception.status_code, 422)

    def test_rejects_bad_repository_before_network_and_caps_file_size(self):
        with patch.object(marketplace, "_github_json") as fetch:
            for name in ("..", "../payload", "name?query=1", "name%2Fpayload"):
                with self.assertRaises(HTTPException) as error:
                    marketplace.package("Author", name, "theme")
                self.assertEqual(error.exception.status_code, 400)
            fetch.assert_not_called()
            fetch.return_value = {**github_file(ADDON), "size": marketplace.MANIFEST_SIZE + 1}
            with self.assertRaises(HTTPException) as error:
                marketplace.package("Author", "Sample", "addon")
            self.assertEqual(error.exception.status_code, 422)

    def test_github_errors_are_reported_without_upstream_body(self):
        for upstream, expected in ((404, 404), (429, 503), (302, 502), (500, 502)):
            error = HTTPError("https://api.github.com/", upstream, "Internal message", {}, None)
            with self.subTest(upstream=upstream), patch.object(marketplace.github, "open", side_effect=error):
                with self.assertRaises(HTTPException) as result:
                    marketplace.package("Author", "Sample", "addon")
                self.assertEqual(result.exception.status_code, expected)
                self.assertNotIn("Internal message", result.exception.detail)


if __name__ == "__main__":
    unittest.main()
