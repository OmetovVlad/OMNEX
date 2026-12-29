import unittest
from unittest.mock import Mock, call, patch

from app import __main__ as app_entry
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


class QuickTunnelTests(unittest.TestCase):
    def test_manual_launch_uses_supervisor_when_quick_tunnel_is_configured(self):
        with (
            patch("dotenv.dotenv_values", return_value={"EXPOSURE_MODE": "quick-tunnel"}),
            patch.object(supervisor, "run") as run,
            patch("app.services.updater.finish_pending") as finish,
        ):
            app_entry.main(configured_quick_tunnel=True)
        run.assert_called_once_with()
        finish.assert_not_called()

    def test_updates_default_menu_and_personal_buttons_with_omnex_title(self):
        url = "https://new.trycloudflare.com"
        settings = {"TELEGRAM_BOT_TOKEN": "test-token", "TELEGRAM_ALLOWED_IDS": "123, 123, 456"}
        button = {"type": "web_app", "text": "OMNEX", "web_app": {"url": url}}
        with (
            patch.object(supervisor, "env", return_value=settings),
            patch.object(supervisor.telegram, "api", return_value=True) as api,
        ):
            self.assertTrue(supervisor.update_menu(url))
            self.assertEqual(api.call_args_list, [
                call("test-token", "setChatMenuButton", menu_button=button),
                call("test-token", "setChatMenuButton", chat_id=123, menu_button=button),
                call("test-token", "setChatMenuButton", chat_id=456, menu_button=button),
            ])
            api.reset_mock()
            supervisor.announce(url)
            self.assertEqual(api.call_count, 2)
            for attempt, uid in zip(api.call_args_list, (123, 456)):
                self.assertEqual(attempt.args, ("test-token", "sendMessage"))
                self.assertEqual(attempt.kwargs["chat_id"], uid)
                self.assertEqual(attempt.kwargs["reply_markup"], {
                    "inline_keyboard": [[{"text": "Открыть OMNEX", "web_app": {"url": url}}]],
                })

    def test_waits_until_ready_retries_telegram_and_rotates_address(self):
        first = "https://first.trycloudflare.com"
        second = "https://second.trycloudflare.com"
        timeline = Mock()
        tunnel, backend = timeline.tunnel, timeline.backend
        tunnel.start.side_effect = [first, second]
        clock = 0

        def sleep(seconds):
            nonlocal clock
            clock += seconds
            if clock >= 40:
                raise KeyboardInterrupt

        tunnel.alive.side_effect = lambda: clock < 35 or tunnel.start.call_count >= 2
        backend.alive.return_value = True
        timeline.healthy.side_effect = [False, True, True, True]
        timeline.update_menu.side_effect = [False, True, True]
        settings = {"ALLOWED_ORIGINS": "https://old.trycloudflare.com,http://localhost:5173"}
        with (
            patch.object(supervisor, "TEST", False),
            patch.object(supervisor, "env", return_value=settings),
            patch.object(supervisor, "port", return_value=8787),
            patch.object(supervisor, "Tunnel", return_value=tunnel),
            patch.object(supervisor, "Backend", return_value=backend),
            patch.object(supervisor, "update_env", timeline.update_env),
            patch.object(supervisor, "healthy", timeline.healthy),
            patch.object(supervisor, "update_menu", timeline.update_menu),
            patch.object(supervisor, "announce", timeline.announce),
            patch.object(supervisor, "log"),
            patch.object(supervisor.time, "sleep", side_effect=sleep),
            patch.object(supervisor.time, "monotonic", side_effect=lambda: clock),
        ):
            with self.assertRaises(KeyboardInterrupt):
                supervisor.serve_quick_tunnel()

        self.assertEqual(timeline.healthy.call_args_list, [call(first), call(first), call(first), call(second)])
        self.assertEqual(timeline.update_menu.call_args_list, [call(first), call(first), call(second)])
        self.assertEqual(timeline.announce.call_args_list, [call(first), call(second)])
        for attempt, url in zip(timeline.update_env.call_args_list, (first, second), strict=True):
            settings = {
                "PUBLIC_URL": url, "COOKIE_SECURE": "true",
                "ALLOWED_ORIGINS": f"{url},http://127.0.0.1:8787,http://localhost:8787,http://localhost:5173",
            }
            self.assertEqual(attempt.args, (settings,))
            timeline.assert_has_calls([
                call.update_env(settings), call.backend.stop(), call.backend.start(),
                call.healthy(url),
            ])
        self.assertEqual(timeline.mock_calls[-2:], [call.tunnel.stop(), call.backend.stop()])


if __name__ == '__main__':
    unittest.main()
