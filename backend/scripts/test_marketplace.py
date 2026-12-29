import base64
import json
import tempfile
import unittest
from pathlib import Path
from io import BytesIO
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit



from app.core.exceptions import AppError
from app.api.exception_handlers import STATUS_CODES
from app.services import marketplace, theme_assets
from app.api.router.v1 import marketplace as market_api, theme_assets as assets_api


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
    def test_summary_checks_the_commit_without_loading_theme_assets(self):
        manifest = {**THEME, "schema_version": 2}
        raw = json.dumps(manifest).encode()
        with patch.object(marketplace, "raw_file", return_value=raw), \
                patch.object(marketplace, "head_commit", return_value="b" * 40), \
                patch.object(theme_assets, "prepare") as prepare:
            data = marketplace.package("Author", "Night", "theme", summary=True)
            self.assertEqual(data["commit"], "b" * 40)
            self.assertEqual(data["revision"], marketplace.blob_sha(raw))
            prepare.assert_not_called()

    def test_catalog_filters_and_caches_public_repository_metadata(self):
        marketplace._catalog.cache_clear()
        self.addCleanup(marketplace._catalog.cache_clear)
        data = {"total_count": 26, "items": [
            {"full_name": "Author/Night", "private": False, "description": "Night theme", "html_url": "https://example.test/"},
            {"full_name": "Author/Hidden", "private": True},
            {"full_name": "Author/..", "private": False},
        ]}
        summary = {"revision": "b" * 40, "manifest": THEME}
        with patch.object(marketplace.github, "open", return_value=BytesIO(json.dumps(data).encode())) as fetch,                 patch.object(marketplace, "_summary", return_value=summary) as read:
            expected = {"items": [{"repo": "Author/Night", "description": "Night theme", **summary}], "more": True}
            self.assertEqual(marketplace._catalog("theme", 1, 0), expected)
            self.assertEqual(marketplace._catalog("theme", 1, 0), expected)
        fetch.assert_called_once()
        read.assert_called_once_with("Author/Night", "theme")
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
                with self.assertRaises(AppError) as error:
                    marketplace.package("Author", "Sample", kind)
                self.assertEqual(STATUS_CODES[type(error.exception)], 422)

    def test_rejects_bad_repository_before_network_and_caps_file_size(self):
        with patch.object(marketplace, "_github_json") as fetch:
            for name in ("..", "../payload", "name?query=1", "name%2Fpayload"):
                with self.assertRaises(AppError) as error:
                    marketplace.package("Author", name, "theme")
                self.assertEqual(STATUS_CODES[type(error.exception)], 400)
            fetch.assert_not_called()
            fetch.return_value = {**github_file(ADDON), "size": marketplace.MANIFEST_SIZE + 1}
            with self.assertRaises(AppError) as error:
                marketplace.package("Author", "Sample", "addon")
            self.assertEqual(STATUS_CODES[type(error.exception)], 422)

    def test_github_errors_are_reported_without_upstream_body(self):
        for upstream, expected in ((404, 404), (429, 503), (302, 502), (500, 502)):
            error = HTTPError("https://api.github.com/", upstream, "Internal message", {}, None)
            with self.subTest(upstream=upstream), patch.object(marketplace.github, "open", side_effect=error):
                with self.assertRaises(AppError) as result:
                    marketplace.package("Author", "Sample", "addon")
                self.assertEqual(STATUS_CODES[type(result.exception)], expected)
                self.assertNotIn("Internal message", str(result.exception))


THEME_V2 = {
    "schema_version": 2, "type": "theme", "name": "Терминал", "description": "Прямые углы", "version": "2.0.0",
    "base": "dark", "style": {"radius": 0, "pills": False, "shadows": "flat", "density": "compact"},
    "fonts": {"sans": {"file": "fonts/sans.woff2", "family": ["IBM Plex Sans"], "weight": "100 900"}, "mono": {"family": ["Consolas"]}},
    "layout": {"areas": ["sidebar rail", "sidebar panel", "sidebar main"]},
    "icons": "icons.svg",
}
SPRITE = b"""<?xml version="1.0"?>
<svg xmlns="http://www.w3.org/2000/svg"><defs>
  <symbol id="send" viewBox="0 0 24 24"><!-- comment --><title>Send</title>
    <g stroke="currentColor" transform="translate(1 1)" class="x" data-x="1">
      <path d="M22 2 11 13" style="stroke-width:3; fill:none" onclick="alert(1)"/>
      <circle cx="5" cy="5" r="2" transform="scale(2)"/>
    </g>
  </symbol>
</defs></svg>"""
COMMIT = "c" * 40


class ThemeV2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        theme_assets.configure(Path(self.tmp.name))

    def raw(self, files):
        def fetch(repo, path, ref, limit):
            self.assertEqual((repo, ref), ("Author/Sample", COMMIT))
            self.assertLessEqual(len(files[path]), limit)
            return files[path]
        return fetch

    def test_package_pins_commit_and_prepares_checked_assets(self):
        files = {"icons.svg": SPRITE, "fonts/sans.woff2": b"wOF2" + b"\0" * 32}
        with patch.object(marketplace, "_github_json", return_value=github_file(THEME_V2)), \
                patch.object(marketplace, "head_commit", return_value=COMMIT), \
                patch.object(marketplace, "github_raw", side_effect=self.raw(files)) as raw:
            result = marketplace.package("Author", "Sample", "theme")
            self.assertEqual(marketplace.package("Author", "Sample", "theme"), result)
        self.assertEqual(raw.call_count, 2, "повторный просмотр берёт файлы из кеша")
        self.assertEqual((result["commit"], result["manifest"]["layout"]), (COMMIT, THEME_V2["layout"]))
        self.assertEqual(result["assets"]["fonts"], ["sans"])
        self.assertEqual(result["assets"]["icons"], {"send": {"width": 24.0, "height": 24.0, "node": [
            ["path", {"stroke": "currentColor", "stroke-width": "3", "fill": "none", "d": "M22 2 11 13", "transform": "translate(1 1)"}],
            ["circle", {"stroke": "currentColor", "cx": "5", "cy": "5", "r": "2", "transform": "translate(1 1) scale(2)"}],
        ]}})
        response = assets_api.font("Author", "Sample", COMMIT, "sans.woff2")
        self.assertEqual(response.media_type, "font/woff2")
        self.assertIn("immutable", response.headers["cache-control"])
        self.assertEqual(response.headers["content-security-policy"], "default-src 'none'")

    def test_font_route_serves_only_prepared_slots(self):
        for args in (("Author", "Sample", COMMIT, "sans.woff2"), ("Author", "Sample", COMMIT, "meta.json"),
                     ("Author", "..", COMMIT, "sans.woff2"), ("Author", "Sample", "HEAD", "sans.woff2")):
            with self.subTest(args=args), self.assertRaises(AppError) as error:
                assets_api.font(*args)
            self.assertEqual(STATUS_CODES[type(error.exception)], 404)

    def test_restore_downloads_assets_again_after_cache_loss(self):
        files = {"icons.svg": SPRITE, "fonts/sans.woff2": b"wOF2"}
        with patch.object(marketplace, "_github_json", return_value=github_file(THEME_V2)), \
                patch.object(marketplace, "github_raw", side_effect=self.raw(files)):
            restored = marketplace.restore_theme_assets("Author", "Sample", marketplace.CommitIn(commit=COMMIT))
        self.assertEqual(restored["fonts"], ["sans"])
        with patch.object(marketplace, "_github_json", return_value=github_file(THEME)), self.assertRaises(AppError) as error:
            marketplace.restore_theme_assets("Author", "Sample", marketplace.CommitIn(commit=COMMIT))
        self.assertEqual(STATUS_CODES[type(error.exception)], 422)

    def test_bad_font_or_icon_files_are_rejected_before_install(self):
        cases = [
            ({"icons.svg": SPRITE, "fonts/sans.woff2": b"\0\1\0\0 truetype"}, "WOFF2"),
            ({"icons.svg": b'<svg xmlns="http://www.w3.org/2000/svg"><symbol id="send"><image href="https://x"/></symbol></svg>'}, "image"),
            ({"icons.svg": b'<!DOCTYPE svg [<!ENTITY x "y">]><svg><symbol id="send"><path d="M0 0"/></symbol></svg>'}, "DOCTYPE"),
            ({"icons.svg": b'<svg><symbol id="send"><path d="M0 0" fill="url(#g)"/></symbol></svg>'}, "fill"),
            ({"icons.svg": b'<svg xmlns:x="https://evil.test"><symbol id="send"><x:script/></symbol></svg>'}, "пространств"),
            ({"icons.svg": b'<svg><symbol id="send"><path d="M0 0"></svg>'}, "Иконки темы"),
        ]
        for files, message in cases:
            theme_assets.configure(Path(tempfile.mkdtemp(dir=self.tmp.name)))
            with self.subTest(message=message), patch.object(marketplace, "_github_json", return_value=github_file(THEME_V2)), \
                    patch.object(marketplace, "head_commit", return_value=COMMIT), \
                    patch.object(marketplace, "github_raw", side_effect=self.raw(files)), self.assertRaises(AppError) as error:
                marketplace.package("Author", "Sample", "theme")
            self.assertEqual(STATUS_CODES[type(error.exception)], 422)
            self.assertIn(message, str(error.exception))

    def test_invalid_v2_themes_are_rejected(self):
        invalid = [
            {k: v for k, v in THEME_V2.items() if k not in ("style", "fonts", "layout", "icons")},
            {**THEME_V2, "script": "theme.js"},
            {**THEME_V2, "css": "body { display: none }"},
            {**THEME_V2, "style": {"radius": 3}},
            {**THEME_V2, "style": {"density": "huge"}},
            {**THEME_V2, "style": {"islands": {"gap": 40}}},
            {**THEME_V2, "style": {"islands": {"radius": -1}}},
            {**THEME_V2, "style": {"islands": {"blur": 30}}},
            {**THEME_V2, "style": {"glow": ["#fff"]}},
            {**THEME_V2, "style": {"glow": ["#111111", "#222222", "#333333", "#444444"]}},
            {**THEME_V2, "style": {"glow": ["url(x)"]}},
            {**THEME_V2, "fonts": {"sans": {"file": "fonts/sans.ttf"}}},
            {**THEME_V2, "fonts": {"sans": {"family": ["Inter'; } body { x: url(y)"]}}},
            {**THEME_V2, "fonts": {"sans": {}}},
            {**THEME_V2, "icons": "../icons.svg"},
            {**THEME_V2, "icons": "icons.png"},
            {**THEME_V2, "layout": {"areas": ["sidebar main panel"]}},
            {**THEME_V2, "layout": {"areas": ["sidebar main panel rail chat"]}},
            {**THEME_V2, "layout": {"areas": ["sidebar main rail", "panel panel"]}},
            {**THEME_V2, "layout": {"areas": ["panel sidebar", "sidebar main", "rail rail"]}},
            {**THEME_V2, "layout": {"areas": ["panel .", ". main", "sidebar rail"]}},
        ]
        for manifest in invalid:
            with self.subTest(manifest=manifest), patch.object(marketplace, "_github_json", return_value=github_file(manifest)):
                with self.assertRaises(AppError) as error:
                    marketplace.package("Author", "Sample", "theme")
                self.assertEqual(STATUS_CODES[type(error.exception)], 422)

    def test_islands_glow_and_canvas_round_trip_with_defaults(self):
        colors = {"bg": "#111214", "side": "#111214", "surface": "#17181b", "surface2": "#1f2125", "line": "#26292e",
                  "fg": "#f3f3f4", "muted": "#9a9ea6", "faint": "#6a6e76", "accent": "#f3f3f4", "accent-hi": "#ffffff",
                  "on-accent": "#0e0f11", "canvas": "#08090a"}
        manifest = {**{k: v for k, v in THEME_V2.items() if k not in ("fonts", "icons")}, "colors": colors,
                    "style": {"islands": {"split": True}, "glow": ["#8b5cf6"]}}
        parsed = marketplace.parse_manifest(json.dumps(manifest).encode()).model_dump(by_alias=True, exclude_none=True)
        self.assertEqual(parsed["colors"]["canvas"], "#08090a")
        self.assertEqual(parsed["style"]["islands"], {"gap": 10, "radius": 20, "main": True, "split": True, "glass": False, "outline": True})
        self.assertEqual(parsed["style"]["glow"], ["#8b5cf6"])
        without = {**manifest, "style": {"radius": 1.5}}
        parsed = marketplace.parse_manifest(json.dumps(without).encode()).model_dump(by_alias=True, exclude_none=True)
        self.assertNotIn("islands", parsed["style"])

    def test_layout_places_follow_main(self):
        self.assertEqual(marketplace.layout_places(["sidebar main panel rail"]), {"sidebar": "left", "panel": "right", "rail": "right"})
        self.assertEqual(marketplace.layout_places(["sidebar rail", "sidebar panel", "sidebar main"]), {"sidebar": "left", "panel": "top", "rail": "top"})
        self.assertEqual(marketplace.layout_places(["rail rail", "main sidebar", "panel panel"]), {"sidebar": "right", "panel": "bottom", "rail": "top"})

    def test_example_themes_are_valid(self):
        examples = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "marketplace-examples"
        for name in ("theme.json", "theme-v2.json"):
            with self.subTest(name=name):
                marketplace.parse_manifest((examples / name).read_bytes())


class CatalogCardTests(unittest.TestCase):
    def test_summary_reads_raw_manifest_with_git_revision(self):
        raw = json.dumps(THEME, ensure_ascii=False).encode()
        with patch.object(marketplace.github, "open", return_value=BytesIO(raw)) as fetch:
            summary = marketplace._summary("Author/Night", "theme")
        self.assertEqual(summary["manifest"], THEME)
        # Тот же хеш, что GitHub API отдаёт как sha файла: по нему список видит обновление.
        self.assertEqual(summary["revision"], marketplace.blob_sha(raw))
        self.assertEqual(fetch.call_args.args[0].full_url, "https://raw.githubusercontent.com/Author/Night/HEAD/omnex.json")
        with patch.object(marketplace.github, "open", return_value=BytesIO(raw)):
            self.assertEqual(marketplace._summary("Author/Night", "addon"), {})
        with patch.object(marketplace.github, "open", return_value=BytesIO(b"{not json")):
            self.assertEqual(marketplace._summary("Author/Night", "theme"), {})

    def test_raw_file_rejects_bad_refs_before_network(self):
        for repo, ref in (("Author/..", "HEAD"), ("Author/Night", "main"), ("Author/Night", "../x")):
            with self.subTest(ref=ref), patch.object(marketplace.github, "open") as fetch, self.assertRaises(AppError):
                marketplace.raw_file(repo, "omnex.json", ref, 100)
            fetch.assert_not_called()

    def test_preview_serves_only_small_images(self):
        marketplace._previews.clear()
        png = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
        with patch.object(marketplace, "raw_file", return_value=png) as fetch:
            response = market_api.preview("Author", "Night", "shots/preview.png", COMMIT)
            market_api.preview("Author", "Night", "shots/preview.png", COMMIT)
        fetch.assert_called_once_with("Author/Night", "shots/preview.png", COMMIT, marketplace.PREVIEW_SIZE)
        self.assertEqual((response.media_type, response.body), ("image/png", png))
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        for path, body in (("preview.svg", png), ("../preview.png", png), ("preview.png", b"<svg onload=alert(1)>")):
            with self.subTest(path=path), patch.object(marketplace, "raw_file", return_value=body), self.assertRaises(AppError):
                market_api.preview("Author", "Other", path, "HEAD")

    def test_light_and_dark_variants(self):
        light = {"bg": "#ffffff", "side": "#f4f4f5", "surface": "#ffffff", "surface2": "#ececee", "line": "#e2e3e6",
                 "fg": "#141518", "muted": "#565a62", "faint": "#7a7e86", "accent": "#141518", "accent-hi": "#2b2d31",
                 "on-accent": "#ffffff"}
        manifest = {**THEME_V2, "colors": COLORS, "variants": {"light": {"colors": light, "glow": ["#8b5cf6"]}}, "preview": "preview.png"}
        parsed = marketplace.parse_manifest(json.dumps(manifest).encode()).model_dump(by_alias=True, exclude_none=True)
        self.assertEqual(parsed["variants"], {"light": {"colors": light, "glow": ["#8b5cf6"]}})
        self.assertEqual(parsed["preview"], "preview.png")
        invalid = [
            {**manifest, "variants": {"dark": {"colors": COLORS}}},  # палитра base — в colors
            {**manifest, "variants": {"light": {"colors": {**light, "muted": "#dddddd"}}}},  # нечитаемо
            {**manifest, "variants": {"light": {"colors": light, "glow": ["#fff"]}}},
            {**manifest, "variants": {"sepia": {"colors": light}}},
            {**manifest, "preview": "preview.gif"},
            {**manifest, "preview": "../preview.png"},
            {**THEME, "preview": "https://example.test/x.png"},
        ]
        for bad in invalid:
            with self.subTest(manifest=bad), self.assertRaises(ValueError):
                marketplace.parse_manifest(json.dumps(bad).encode())


if __name__ == "__main__":
    unittest.main()
