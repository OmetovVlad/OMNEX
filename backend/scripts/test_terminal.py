"""Loopback tests of terminal authentication, shell I/O and process cleanup (ConPTY on Windows, pty elsewhere)."""

import asyncio
import hashlib
import hmac
import json
import os
import re
import socket
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import psutil
import uvicorn
import websockets
from websockets.exceptions import ConnectionClosed, InvalidStatus

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import auth

ORIGIN = "https://terminal.test"
OTHER_ORIGIN = "https://another-terminal.test"
HTTP_ORIGIN = "http://terminal.test"
USERNAME = "terminal-test"
PASSWORD = "local-fixture-password"
SECRET = b"terminal-test-key"
TEST_BOT = "terminal-test-bot-key"
TELEGRAM_ID = 10
PROTOCOL = "omnex-terminal-v1"
START = {"type": "start", "cols": 100, "rows": 25}
WINDOWS = os.name == "nt"
PROMPT = r"PS .+> " if WINDOWS else r"\$ "


def say(first: str, second: str) -> str:
    """Команда, печатающая first+second; в эхе самой команды склеенной строки нет."""
    return f"Write-Output ('{first}' + '{second}')" if WINDOWS else f"echo '{first}''{second}'"


SHELL_PID = "Write-Output ('shell-' + 'pid:' + $PID)" if WINDOWS else 'echo "shell-""pid:$$"'


class TerminalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory(prefix="webapp-terminal-")
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / "Проект с пробелами"
        self.project.mkdir()
        self.totp_secret = auth.new_totp_secret()
        env = patch.dict(os.environ, {
            "AUTH_USER": USERNAME, "AUTH_PASSWORD_HASH": auth.hash_password(PASSWORD),
            "SECRET_KEY": SECRET.decode(), "TOTP_SECRET": self.totp_secret, "COOKIE_SECURE": "true",
            "ALLOWED_ORIGINS": ",".join((ORIGIN, OTHER_ORIGIN, HTTP_ORIGIN)), "DATA_DIR": str(Path(temp.name) / "data"),
            "PROJECT_ROOTS": str(self.project), "WEBAPP_TERMINAL_ENABLED": "true",
            "TELEGRAM_BOT_TOKEN": TEST_BOT, "TELEGRAM_ALLOWED_IDS": str(TELEGRAM_ID), "SHELL": "/bin/sh",
        })
        env.start()
        self.addCleanup(env.stop)
        from app import main
        from app.config import load_config

        from app.bootstrap import initialize
        self.main = initialize(main.app)
        self.settings = patch.multiple(self.main, cfg=load_config(), totp=auth.TotpVerifier(self.totp_secret))
        self.settings.start()
        self.addCleanup(self.settings.stop)
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        self.base = f"127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(main.app, log_level="error", lifespan="off"))
        serving = asyncio.create_task(server.serve(sockets=[listener]))

        async def shutdown():
            server.should_exit = True
            await asyncio.wait_for(serving, 10)

        self.addAsyncCleanup(shutdown)
        async with asyncio.timeout(5):
            while not server.started:
                await asyncio.sleep(.01)

    def request(self, path, *, payload=None, cookie="", token=None, origin=ORIGIN, method=None):
        headers = {"Cookie": cookie, "Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        if origin is not None:
            headers["Origin"] = origin
        request = Request(f"http://{self.base}{path}", data=payload, headers=headers, method=method)
        return urlopen(request, timeout=5)

    async def login(self):
        body = json.dumps({
            "username": USERNAME, "password": PASSWORD,
            "code": auth._totp(self.totp_secret, int(time.time() // 30)),
        }).encode()

        def cookie():
            with self.request("/api/auth/login", payload=body) as response:
                signed = response.headers["Set-Cookie"]
                self.assertIn("HttpOnly", signed)
                self.assertIn("Secure", signed)
                return signed.split(";", 1)[0]

        return await asyncio.to_thread(cookie)

    async def api(self, path, data=None, **options):
        def call():
            payload = None if data is None else json.dumps(data).encode()
            try:
                with self.request(path, payload=payload, **options) as response:
                    return response.status, json.load(response)
            except HTTPError as error:
                with error:
                    return error.code, json.load(error)
        return await asyncio.to_thread(call)

    async def telegram_login(self):
        fields = {"auth_date": str(int(time.time())), "user": json.dumps({"id": TELEGRAM_ID})}
        secret = hmac.new(b"WebAppData", TEST_BOT.encode(), hashlib.sha256).digest()
        check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
        fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        status, response = await self.api("/api/auth/telegram", {"init_data": urlencode(fields)})
        self.assertEqual(status, 200)
        return response["token"]

    def connect(self, cookie="", origin=ORIGIN, headers=None):
        return websockets.connect(f"ws://{self.base}/api/terminal/ws", origin=origin,
                                  additional_headers={"Cookie": cookie, **(headers or {})})

    def telegram_socket(self, origin=ORIGIN, ticket=None, token=None):
        return websockets.connect(f"ws://{self.base}/api/terminal/telegram/ws", origin=origin,
                                  subprotocols=[PROTOCOL, ticket] if ticket else [PROTOCOL],
                                  additional_headers={"Authorization": "Bearer " + token} if token else None)

    async def message(self, websocket):
        return json.loads(await asyncio.wait_for(websocket.recv(), 8))

    async def output(self, websocket, pattern):
        output = ""
        async with asyncio.timeout(10):
            while not (match := re.search(pattern, output)):
                message = await self.message(websocket)
                self.assertEqual(message["type"], "output", message)
                output += message["data"]
                await websocket.send('{"type":"ack"}')
        return match

    async def test_access_requires_opt_in_cookie_mfa_and_allowed_origin(self):
        cookie = await self.login()
        token = auth.make_token(SECRET, USERNAME, 300)
        for request in (
            self.connect(), self.connect(cookie, None), self.connect(cookie, "https://other.test"),
            self.connect(f"{auth.COOKIE_NAME}={token}"),
            self.connect(headers={"Authorization": f"Bearer {cookie.split('=', 1)[1]}"}),
        ):
            with self.assertRaises(InvalidStatus) as failure:
                async with request:
                    self.fail("Forbidden websocket accepted")
            self.assertEqual(failure.exception.response.status_code, 403)
        for setting in ({"terminal_enabled": False}, {"totp_secret": None}, {"cookie_secure": False}):
            with patch.object(self.main, "cfg", replace(self.main.cfg, **setting)):
                with self.assertRaises(InvalidStatus):
                    async with self.connect(cookie):
                        self.fail("Terminal allowed without required setting")

    async def test_rejects_bad_start_messages(self):
        cookie = await self.login()
        for start in ({**START, "rows": True}, {**START, "cwd": str(self.project.parent)}, ["start"]):
            async with self.connect(cookie) as websocket:
                await websocket.send(json.dumps(start))
                self.assertEqual((await self.message(websocket))["type"], "error")
                with self.assertRaises(ConnectionClosed):
                    await self.message(websocket)

    @unittest.skipUnless(WINDOWS, "PowerShell есть только на Windows")
    async def test_real_powershell_and_job_cleanup(self):
        cookie = await self.login()
        async with self.connect(cookie) as websocket:
            await websocket.send(json.dumps({**START, "cwd": str(self.project)}))
            self.assertEqual(await self.message(websocket), {"type": "ready", "cwd": str(self.project), "shell": "PowerShell"})
            await self.output(websocket, r"PS .+> ")
            async with self.connect(cookie) as other:
                self.assertEqual((await self.message(other))["type"], "error")

            await websocket.send(json.dumps({"type": "resize", "cols": 90, "rows": 23}))
            command = "if (!$env:SECRET_KEY) { Write-Output ('Пров' + 'ерка-' + (Get-Host).UI.RawUI.WindowSize.Width) }"
            await websocket.send(json.dumps({"type": "input", "data": command + "\r"}))
            await self.output(websocket, r"Проверка-90")

            command = "Write-Output ('WAIT-' + 'START'); Start-Sleep -Seconds 30"
            await websocket.send(json.dumps({"type": "input", "data": command + "\r"}))
            await self.output(websocket, "WAIT-START")
            await websocket.send(json.dumps({"type": "input", "data": "\x03"}))
            await self.output(websocket, r"PS .+> ")

            command = '$child = Start-Process "$PSHOME\\powershell.exe" "-NoProfile -Command Start-Sleep -Seconds 60" -WindowStyle Hidden -PassThru; Write-Output ("child-" + "pid:" + $child.Id)'
            await websocket.send(json.dumps({"type": "input", "data": command + "\r"}))
            child = psutil.Process(int((await self.output(websocket, r"child-pid:(\d+)"))[1]))
            self.addCleanup(lambda: child.kill() if child.is_running() else None)
            self.assertTrue(child.is_running())

            def logout():
                with self.request("/api/auth/logout", payload=b"", cookie=cookie):
                    pass

            await asyncio.to_thread(logout)
            async with asyncio.timeout(8):
                while True:
                    message = await self.message(websocket)
                    if message["type"] == "error":
                        self.assertEqual(message["text"], "Сеанс входа завершён")
                        break
                    await websocket.send('{"type":"ack"}')
                with self.assertRaises(ConnectionClosed):
                    await self.message(websocket)
            await asyncio.to_thread(child.wait, 5)

    @unittest.skipIf(WINDOWS, "pty: macOS и Linux")
    async def test_real_posix_shell_and_cleanup(self):
        cookie = await self.login()
        async with self.connect(cookie) as websocket:
            await websocket.send(json.dumps({**START, "cwd": str(self.project)}))
            self.assertEqual(await self.message(websocket), {"type": "ready", "cwd": str(self.project), "shell": "sh"})
            await self.output(websocket, PROMPT)
            await websocket.send(json.dumps({"type": "resize", "cols": 90, "rows": 23}))
            command = 'echo "X${SECRET_KEY:-clean}" "$(stty size)"; pwd'
            await websocket.send(json.dumps({"type": "input", "data": command + "\r"}))
            await self.output(websocket, r"Xclean 23 90\s+" + re.escape(str(self.project)))

            await websocket.send(json.dumps({"type": "input", "data": say("WAIT-", "START") + "; sleep 30\r"}))
            await self.output(websocket, "WAIT-START")
            await websocket.send(json.dumps({"type": "input", "data": "\x03"}))
            await self.output(websocket, PROMPT)

            command = 'sleep 60 & echo "child-""pid:$!"'
            await websocket.send(json.dumps({"type": "input", "data": command + "\r"}))
            child = psutil.Process(int((await self.output(websocket, r"child-pid:(\d+)"))[1]))
            self.addCleanup(lambda: child.kill() if child.is_running() else None)

            def logout():
                with self.request("/api/auth/logout", payload=b"", cookie=cookie):
                    pass

            await asyncio.to_thread(logout)
            async with asyncio.timeout(8):
                while True:
                    message = await self.message(websocket)
                    if message["type"] == "error":
                        self.assertEqual(message["text"], "Сеанс входа завершён")
                        break
                    await websocket.send('{"type":"ack"}')
        await asyncio.to_thread(child.wait, 5)

    async def test_disconnect_stops_shell(self):
        cookie = await self.login()
        async with self.connect(cookie) as websocket:
            await websocket.send(json.dumps({**START, "cwd": str(self.project)}))
            self.assertEqual((await self.message(websocket))["type"], "ready")
            await self.output(websocket, PROMPT)
            await websocket.send(json.dumps({"type": "input", "data": SHELL_PID + "\r"}))
            process = psutil.Process(int((await self.output(websocket, r"shell-pid:(\d+)"))[1]))
            self.addCleanup(lambda: process.kill() if process.is_running() else None)
        await asyncio.to_thread(process.wait, 5)

    async def test_telegram_session_gets_one_time_https_ticket_without_credentials(self):
        token = await self.telegram_login()
        status, meta = await self.api("/api/meta", token=token)
        self.assertEqual(status, 200)
        self.assertIs(meta["terminal"], False)
        self.assertIs(meta["terminal_telegram"], True)
        old_token = auth.make_token(SECRET, USERNAME, 300)
        web_token = auth.make_token(SECRET, USERNAME, 300, mfa=True)
        expired_token = auth.make_token(SECRET, USERNAME, -60, telegram_id=TELEGRAM_ID)
        unlisted_token = auth.make_token(SECRET, USERNAME, 300, telegram_id=TELEGRAM_ID + 1)
        for options, expected in (
            ({}, 401),
            ({"cookie": f"{auth.COOKIE_NAME}={token}"}, 401),
            ({"token": old_token}, 401),
            ({"token": web_token}, 401),
            ({"token": expired_token}, 401),
            ({"token": unlisted_token}, 401),
            ({"token": token, "origin": None}, 403),
            ({"token": token, "origin": HTTP_ORIGIN}, 403),
        ):
            status, _ = await self.api("/api/terminal/unlock", method="POST", **options)
            self.assertEqual(status, expected)
        with self.assertRaises(InvalidStatus):
            async with self.telegram_socket(token=token):
                self.fail("The WebSocket accepted a Telegram bearer without a ticket")

        status, unlocked = await self.api("/api/terminal/unlock", method="POST", token=token)
        self.assertEqual(status, 200)
        ticket = unlocked["ticket"]
        _, me = await self.api("/api/auth/me", token=ticket)
        self.assertIs(me["authenticated"], False)
        for bad_origin in (OTHER_ORIGIN, HTTP_ORIGIN):
            with self.assertRaises(InvalidStatus):
                async with self.telegram_socket(origin=bad_origin, ticket=ticket):
                    self.fail("Ticket worked from a different origin")
        async with self.telegram_socket(ticket=ticket) as websocket:
            self.assertEqual(websocket.subprotocol, PROTOCOL)
            await websocket.send(json.dumps({**START, "cwd": str(self.project)}))
            self.assertEqual((await self.message(websocket))["type"], "ready")
            await self.output(websocket, PROMPT)
            await websocket.send(json.dumps({"type": "input", "data": say("TG-", "CHECK") + "\r"}))
            await self.output(websocket, "TG-CHECK")
        with self.assertRaises(InvalidStatus):
            async with self.telegram_socket(ticket=ticket):
                self.fail("A consumed ticket was reused")

    async def test_telegram_expired_ticket_cannot_connect(self):
        token = await self.telegram_login()
        with patch("app.terminal.TICKET_SECONDS", -1):
            status, unlocked = await self.api("/api/terminal/unlock", method="POST", token=token)
        self.assertEqual(status, 200)
        with self.assertRaises(InvalidStatus):
            async with self.telegram_socket(ticket=unlocked["ticket"]):
                self.fail("An expired ticket was accepted")


if __name__ == "__main__":
    unittest.main()
