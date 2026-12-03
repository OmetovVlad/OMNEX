"""Мастер установки: шаблоны nginx/Cloudflare, ключ туннеля, Telegram, команды туннеля супервизора.

    python -m unittest scripts.test_wizard
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.wizard import cloudflare, telegram, vps  # noqa: E402
from app.wizard.__main__ import Wizard  # noqa: E402
from scripts import supervisor  # noqa: E402


class ProjectAccessTests(unittest.TestCase):
    def setUp(self):
        self.wizard = Wizard.__new__(Wizard)

    def test_new_install_offers_full_access_by_default(self):
        with (
            patch.dict(os.environ, {"PROJECT_ROOTS": ""}),
            patch.object(self.wizard, "env", return_value={}),
            patch.object(self.wizard, "save") as save,
            patch("app.wizard.ui.choose", return_value="all") as choose,
        ):
            self.wizard.projects()
        self.assertEqual(choose.call_args.kwargs["default"], "all")
        self.assertEqual(save.call_args.args[0]["PROJECT_ROOTS"], "*")

    def test_reconfigure_keeps_existing_restricted_scope_by_default(self):
        roots = {"PROJECT_ROOTS": str(Path.home() / "Projects")}
        with (
            patch.object(self.wizard, "env", return_value=roots),
            patch.object(self.wizard, "save") as save,
            patch.object(self.wizard, "project_folders", return_value=roots["PROJECT_ROOTS"]) as select,
            patch("app.wizard.ui.choose", return_value="projects") as choose,
        ):
            self.wizard.projects()
        self.assertEqual(choose.call_args.kwargs["default"], "projects")
        select.assert_called_once_with((roots["PROJECT_ROOTS"],))
        self.assertEqual(save.call_args.args[0]["PROJECT_ROOTS"], roots["PROJECT_ROOTS"])

    def test_full_access_keeps_configured_project_shortcuts(self):
        roots = {"PROJECT_ROOTS": str(Path.home() / "Projects")}
        with (
            patch.object(self.wizard, "env", return_value=roots),
            patch.object(self.wizard, "save") as save,
            patch("app.wizard.ui.choose", return_value="all"),
        ):
            self.wizard.projects()
        self.assertEqual(save.call_args.args[0]["PROJECT_ROOTS"], f"*, {roots['PROJECT_ROOTS']}")


class VpsTests(unittest.TestCase):
    def test_domain_validation(self):
        for good in ("omnex.example.com", "a.io", "my-app.example.co.uk"):
            self.assertIsNone(vps.valid_domain(good), good)
        for bad in ("https://x.com", "x.com/path", "localhost", "-a.com", "a..com", "под.рф"):
            self.assertIsNotNone(vps.valid_domain(bad), bad)

    def test_authorized_key_allows_only_one_reverse_port(self):
        line = vps.authorized_keys_line("ssh-ed25519 AAAAkey", 23456, "omnex.example.com")
        self.assertTrue(line.startswith('restrict,port-forwarding,permitlisten="127.0.0.1:23456",'
                                        'permitopen="127.0.0.1:23456" ssh-ed25519 AAAAkey'))
        self.assertNotIn('"none"', line)  # sshd отбрасывает строку с permitopen="none"
        self.assertTrue(line.endswith(" omnex:omnex.example.com"))

    def test_nginx_config_proxies_websockets_to_tunnel_port(self):
        text = vps.nginx_config("omnex.example.com", 23456)
        for part in ("server_name omnex.example.com;", "proxy_pass http://127.0.0.1:23456;",
                     "map $http_upgrade $omnex_upgrade_23456", "proxy_set_header Connection $omnex_upgrade_23456;",
                     "proxy_set_header X-Real-IP $remote_addr;", "listen [::]:80;"):
            self.assertIn(part, text)
        self.assertNotIn("listen [::]:80;", vps.nginx_config("omnex.example.com", 23456, ipv6=False))

    def test_generated_key_is_reused_and_private(self):
        with tempfile.TemporaryDirectory() as folder:
            first = vps.generate_key(Path(folder), "omnex@test")
            second = vps.generate_key(Path(folder), "omnex@test")
            self.assertEqual(first, second)
            self.assertTrue(first.startswith("ssh-ed25519 "))
            private = (Path(folder) / "id_ed25519").read_text()
            self.assertIn("BEGIN OPENSSH PRIVATE KEY", private)
            if os.name != "nt":
                self.assertEqual((Path(folder) / "id_ed25519").stat().st_mode & 0o777, 0o600)

    def test_known_hosts_line_uses_port_brackets(self):
        class Key:
            def get_name(self):
                return "ssh-ed25519"

            def get_base64(self):
                return "AAAA"

        self.assertEqual(vps.known_hosts_line("1.2.3.4", 22, Key()), "1.2.3.4 ssh-ed25519 AAAA\n")
        self.assertEqual(vps.known_hosts_line("1.2.3.4", 2222, Key()), "[1.2.3.4]:2222 ssh-ed25519 AAAA\n")


class CloudflareTests(unittest.TestCase):
    def test_config_routes_domain_to_local_backend(self):
        text = cloudflare.config_text("0b1c2d3e-0000-4000-8000-123456789abc", Path("C:/x y/id.json"), "a.example.com", 8787)
        self.assertIn("tunnel: 0b1c2d3e-0000-4000-8000-123456789abc\n", text)
        self.assertIn('credentials-file: "C:\\\\x y\\\\id.json"' if os.name == "nt" else 'credentials-file: "C:/x y/id.json"', text)
        self.assertIn("  - hostname: a.example.com\n    service: http://127.0.0.1:8787\n", text)
        self.assertTrue(text.endswith("  - service: http_status:404\n"))

    def test_tunnel_id_from_create_output(self):
        output = "Tunnel credentials written to /x.json\nCreated tunnel omnex-pc with id 0b1c2d3e-0000-4000-8000-123456789abc\n"
        self.assertEqual(cloudflare.tunnel_id_from(output), "0b1c2d3e-0000-4000-8000-123456789abc")
        self.assertIsNone(cloudflare.tunnel_id_from("error"))


class TelegramTests(unittest.TestCase):
    def test_token_format(self):
        self.assertIsNone(telegram.valid_token("123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"))
        self.assertIsNotNone(telegram.valid_token("123456789"))
        self.assertIsNotNone(telegram.valid_token("bot123:short"))

    def test_starters_only_private_start_messages(self):
        updates = [
            {"update_id": 1, "message": {"text": "hi", "from": {"id": 5}, "chat": {"type": "private"}}},
            {"update_id": 2, "message": {"text": "/start", "from": {"id": 6, "first_name": "Ann"}, "chat": {"type": "group"}}},
            {"update_id": 3, "message": {"text": "/start", "from": {"id": 7, "first_name": "Bob", "username": "bob"},
                                         "chat": {"type": "private"}}},
            {"update_id": 4, "message": {"text": "/start x", "from": {"id": 7}, "chat": {"type": "private"}}},
        ]
        users = telegram.starters(updates)
        self.assertEqual([u["id"] for u in users], [7])
        self.assertEqual(telegram.describe(users[0]), "Bob (@bob), ID 7")

    def test_menu_button_for_everyone_and_each_user(self):
        calls = []
        with patch.object(telegram, "api", side_effect=lambda token, method, **params: calls.append((method, params))):
            telegram.setup_menu("t", "https://a.example.com", [7])
        self.assertEqual(calls[0][0], "setChatMenuButton")
        self.assertNotIn("chat_id", calls[0][1])
        self.assertEqual(calls[0][1]["menu_button"]["web_app"]["url"], "https://a.example.com")
        self.assertEqual([c[0] for c in calls[1:]], ["setChatMenuButton", "sendMessage"])
        self.assertEqual(calls[2][1]["chat_id"], 7)


class SupervisorTunnelTests(unittest.TestCase):
    settings = {"TUNNEL_SSH_HOST": "203.0.113.5", "TUNNEL_SSH_PORT": "2222", "TUNNEL_SSH_USER": "omnex-tunnel",
                "TUNNEL_REMOTE_PORT": "23456", "DATA_DIR": "data"}

    def test_ssh_command_is_strict_reverse_tunnel(self):
        with patch.object(supervisor, "ssh_binary", return_value="ssh"), patch.object(supervisor, "port", return_value=8787):
            command = supervisor.ssh_command(self.settings)
        self.assertEqual(command[:3], ["ssh", "-N", "-T"])
        self.assertIn("StrictHostKeyChecking=yes", command)
        self.assertIn("BatchMode=yes", command)
        self.assertIn("ExitOnForwardFailure=yes", command)
        self.assertEqual(command[command.index("-R") + 1], "127.0.0.1:23456:127.0.0.1:8787")
        self.assertEqual(command[command.index("-p") + 1], "2222")
        self.assertEqual(command[-1], "omnex-tunnel@203.0.113.5")
        known = next(c for c in command if c.startswith("UserKnownHostsFile="))
        self.assertTrue(known.endswith('/data/tunnel/known_hosts"'), known)

    def test_cloudflare_command_requires_config(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(supervisor, "cloudflared", return_value="cloudflared"):
            settings = {"DATA_DIR": folder}
            with self.assertRaises(RuntimeError):
                supervisor.cloudflare_command(settings)
            config = Path(folder) / "cloudflare" / "config.yml"
            config.parent.mkdir()
            config.write_text("tunnel: x\n")
            self.assertEqual(supervisor.cloudflare_command(settings),
                             ["cloudflared", "tunnel", "--no-autoupdate", "--config", str(config), "run"])


if __name__ == "__main__":
    unittest.main()
