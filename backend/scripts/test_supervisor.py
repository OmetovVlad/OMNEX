import unittest
from unittest.mock import Mock, patch

from scripts import supervisor


class ExternalSupervisorTests(unittest.TestCase):
    def test_external_start_preserves_domain_and_does_not_create_quick_tunnel(self):
        settings = {'EXPOSURE_MODE':'external', 'EXTERNAL_PUBLIC_URL':'https://app.example.com',
                    'PUBLIC_URL':'https://legacy.trycloudflare.com', 'ALLOWED_ORIGINS':'https://legacy.trycloudflare.com'}
        backend = Mock()
        with patch.object(supervisor, 'env', return_value=settings), \
             patch.object(supervisor, 'update_env') as update, \
             patch.object(supervisor, 'update_menu') as menu, \
             patch.object(supervisor, 'Backend', return_value=backend), \
             patch.object(supervisor, 'Tunnel') as tunnel, \
             patch.object(supervisor.socket, 'socket'), \
             patch.object(supervisor, 'TEST', False), \
             patch.object(supervisor, 'log'), \
             patch.object(supervisor.time, 'sleep', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                supervisor.main()
        backend.start.assert_called_once()
        tunnel.assert_not_called()
        menu.assert_not_called()
        self.assertEqual(update.call_args.args[0], {
            'PUBLIC_URL':'https://app.example.com',
            'ALLOWED_ORIGINS':'https://legacy.trycloudflare.com,https://app.example.com', 'COOKIE_SECURE':'true'})

    def test_paths_match_platform(self):
        self.assertTrue(supervisor.PY.name.startswith('python'), supervisor.PY)
        self.assertEqual(supervisor.NO_WINDOW, 0x08000000 if supervisor.os.name == 'nt' else 0)

    def test_invalid_external_url_does_not_start_backend(self):
        for url in ('http://example.org','https://example.org/path','https://u:p@example.org','https://example.org?query'):
            with self.subTest(url=url), \
                 patch.object(supervisor, 'env', return_value={'EXTERNAL_PUBLIC_URL':url}), \
                 patch.object(supervisor, 'Backend') as backend:
                with self.assertRaises(ValueError):
                    supervisor.serve_external()
                backend.assert_not_called()


if __name__ == '__main__':
    unittest.main()
