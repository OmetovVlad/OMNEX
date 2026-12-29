"""MCP configuration and registry regressions; isolated from the user's Codex home."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from io import BytesIO

import tomllib
from app.core.exceptions import Conflict, InvalidInput, StorageFailure

from app.entities.mcp import ServerIn
from app.repositories.mcp import McpRepository
from app.services.mcp import McpService
from app.integrations import mcp_registry


class McpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.path = self.home / 'config.toml'
        self.repo = McpRepository(self.home, lambda: None)
        self.service = McpService(self.repo)

    def test_install_preserves_existing_configuration_and_comments(self):
        self.path.write_text('# Keep this comment\nmodel = "test-model"\n[mcp_servers.existing]\nurl = "https://example.org/mcp"\n', 'utf-8')
        self.service.install(ServerIn(name='new', transport='stdio', command='npx', args=['-y', '@test/mcp@1.0'], env={'API_KEY': 'secret'}))
        text = self.path.read_text('utf-8')
        self.assertIn('# Keep this comment', text)
        data = tomllib.loads(text)
        self.assertEqual(data['model'], 'test-model')
        self.assertEqual(data['mcp_servers']['existing']['url'], 'https://example.org/mcp')
        self.assertEqual(data['mcp_servers']['new']['env']['API_KEY'], 'secret')
        self.assertNotIn('secret', json.dumps(self.service.installed()))
        self.service.remove('new')
        self.assertEqual([s['name'] for s in self.service.installed()], ['existing'])

    def test_duplicate_does_not_overwrite_credentials(self):
        body = ServerIn(name='docs', transport='http', url='https://example.org/mcp', headers={'Authorization': 'Bearer secret'})
        self.service.install(body)
        before = self.path.read_bytes()
        with self.assertRaises(Conflict):
            self.service.install(body)
        self.assertEqual(self.path.read_bytes(), before)

    def test_invalid_names_and_urls_cannot_modify_config(self):
        for name, url in [('webapp_browser', 'https://example.org'), ('a.b', 'https://example.org'), ('valid', 'file:///tmp/x'), ('valid', 'https://{tenant}.example.org'), ('valid', 'https://user:pass@example.org')]:
            with self.subTest(name=name, url=url), self.assertRaises(InvalidInput):
                self.service.install(ServerIn(name=name, transport='http', url=url))
        self.assertFalse(self.path.exists())

    def test_broken_config_is_preserved(self):
        self.path.write_text('invalid = [', 'utf-8')
        with self.assertRaises(StorageFailure):
            self.service.install(ServerIn(name='docs', transport='http', url='https://example.org'))
        self.assertEqual(self.path.read_text(), 'invalid = [')

    def test_registry_filters_inactive_and_passes_cursor(self):
        data = {'servers': [{'server': {'name': name}, '_meta': {'io.modelcontextprotocol.registry/official': {'status': status}}} for name, status in [('active', 'active'), ('old', 'deprecated')]], 'metadata': {'nextCursor': 'next'}}
        with patch.object(mcp_registry, 'urlopen', return_value=BytesIO(json.dumps(data).encode())) as call:
            result = mcp_registry.catalog('github', 'opaque:cursor')
        self.assertEqual(result, {'servers': [{'name': 'active'}], 'nextCursor': 'next'})
        self.assertIn('version=latest', call.call_args.args[0].full_url)
        self.assertIn('cursor=opaque%3Acursor', call.call_args.args[0].full_url)

    def test_config_changed_by_another_app_is_not_overwritten(self):
        self.path.write_text('model = "first"\n', 'utf-8')
        original, doc = self.repo._read()
        self.path.write_text('model = "second"\n', 'utf-8')
        with self.assertRaises(Conflict):
            self.repo._write(original, doc)
        self.assertEqual(tomllib.loads(self.path.read_text())['model'], 'second')


if __name__ == '__main__':
    unittest.main()
