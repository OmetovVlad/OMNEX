"""Real shared browser regression, using only a local fixture website."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import io
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.browser import Browser, BrowserError
from scripts import login_browser

HTML = b'''<!doctype html><title>Browser fixture</title><body style="height:2400px">
<h1>Live browser test</h1><label>Name<input id="name"></label>
<button onclick="document.querySelector('#out').textContent=document.querySelector('#name').value">Submit</button>
<p id="out"></p><a href="/second">Second page</a>
<button onclick="window.open('/popup')">Popup</button>
<button onclick="alert('Dialog test')">Alert</button>
<script>localStorage.setItem('persisted','yes')</script></body>'''


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(HTML)

    def log_message(self, *args):
        pass


class BrowserTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(os.name == 'nt', 'Windows browser lifecycle')
    def test_desktop_browser_exits_with_backend_process(self):
        import ctypes
        from ctypes import wintypes
        with tempfile.TemporaryDirectory(prefix='webapp-browser-lifecycle-') as temp:
            code = '''
import asyncio, json, sys
from pathlib import Path
from types import SimpleNamespace
from app.browser import Browser, BrowserError
async def main():
    browser = Browser(SimpleNamespace(data_dir=Path(sys.argv[1]), port=0))
    await browser.ensure()
    print(json.dumps({'pid': browser.desktop.process.pid}), flush=True)
    await asyncio.Event().wait()
asyncio.run(main())
'''
            backend = subprocess.Popen([sys.executable, '-c', code, temp], stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, env={**os.environ, 'WEBAPP_BROWSER_MODE':'desktop'},
                creationflags=subprocess.CREATE_NO_WINDOW)
            handle = None
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            try:
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor() as reader:
                    line = reader.submit(backend.stdout.readline)
                    try:
                        data = json.loads(line.result(timeout=40))
                    except BaseException:
                        backend.kill()
                        raise
                handle = kernel.OpenProcess(0x100000, False, data['pid'])  # SYNCHRONIZE
                self.assertTrue(handle, 'Browser must be alive before backend termination')
                backend.kill()
                backend.wait(timeout=5)
                self.assertEqual(kernel.WaitForSingleObject(handle, 10000), 0,
                                 'Backend termination must also close its own browser')
            finally:
                if backend.poll() is None:
                    backend.kill()
                backend.communicate(timeout=10)
                if handle:
                    kernel.CloseHandle(handle)

    async def test_manual_login_blocks_automation_and_stream_start(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            profile = root / 'browser-profile'
            profile.mkdir()
            marker = profile / '.manual-login'
            marker.write_text('test')
            browser = Browser(SimpleNamespace(data_dir=root, port=8787))
            self.assertTrue(browser.state()['local_login'])
            with self.assertRaises(ValueError):
                await browser.ensure()
            queue = await browser.subscribe('phone')
            self.assertIsNone(browser.context)
            self.assertTrue((await queue.get())['local_login'])
            await browser.unsubscribe('phone')
            marker.unlink()
            self.assertFalse(browser.state()['local_login'])

    def test_login_launcher_uses_webapp_profile_and_retires_old_cookie_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            profile = root / 'browser-profile'
            profile.mkdir()
            (profile / 'webapp-cookies.json').write_text('[]')
            cfg = SimpleNamespace(data_dir=root, port=8787, secret_key=b'test', auth_user='test', allowed_origins=[])
            process = Mock()
            def launch(args):
                self.assertTrue((profile / '.manual-login').exists())
                self.assertIn(f'--user-data-dir={profile.resolve()}', args)
                self.assertFalse(any('remote-debugging' in a or 'headless' in a for a in args))
                self.assertFalse((profile / 'webapp-cookies.json').exists())
                return process
            with patch.object(login_browser, 'load_config', return_value=cfg), \
                 patch.object(login_browser.urllib.request, 'urlopen', side_effect=[io.BytesIO(b'{"local_login":false}'), io.BytesIO(b'{"ok":true}')]), \
                 patch.object(login_browser.subprocess, 'Popen', side_effect=launch), \
                 patch.object(login_browser, 'installed_browser', return_value=Path('msedge')), \
                 patch.dict('os.environ', {'WEBAPP_BROWSER_CHANNEL':'msedge'}):
                login_browser.main()
            process.wait.assert_called_once()
            self.assertFalse((profile / '.manual-login').exists())
            self.assertTrue((profile / 'webapp-cookies.before-manual-login.json').exists())

    async def test_live_frames_control_actions_and_persistence(self):
        with tempfile.TemporaryDirectory() as temp:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            browser = Browser(SimpleNamespace(data_dir=Path(temp), port=8787))
            try:
                queue = await browser.subscribe("phone", "agent")
                await browser.subscribe("desktop", "agent")
                lane = browser.lanes["agent"]
                url = f"http://127.0.0.1:{server.server_port}"
                snapshot = await browser.action({"action": "navigate", "url": url}, sid="agent")
                if browser.mode() == 'desktop':
                    self.assertNotIn('Headless', await lane.page.evaluate('navigator.userAgent'))
                    self.assertFalse(await lane.page.evaluate('navigator.webdriver'))
                refs = {e["text"]: e["ref"] for e in snapshot["elements"]}
                await browser.action({"action": "fill", "ref": refs["Name"], "text": "Hello browser"}, sid="agent")
                snapshot = await browser.action({"action": "snapshot"}, sid="agent")
                refs = {e["text"]: e["ref"] for e in snapshot["elements"]}
                await browser.action({"action": "click", "ref": refs["Submit"]}, sid="agent")
                self.assertEqual(await lane.page.locator("#out").inner_text(), "Hello browser")
                frame = None
                for _ in range(30):
                    event = await asyncio.wait_for(queue.get(), 3)
                    if event["type"] == "frame":
                        frame = event
                        break
                self.assertTrue(frame and len(frame["data"]) > 100)
                self.assertEqual(frame["lane"], "agent")
                await browser.control("phone", True)
                with self.assertRaises(ValueError):
                    await browser.control("desktop", True)
                with self.assertRaises(ValueError):
                    await browser.action({"action": "key", "key": "Enter"}, viewer="desktop")
                waiting = asyncio.create_task(browser.action({"action": "snapshot"}, sid="agent"))
                await asyncio.sleep(0.1)
                self.assertFalse(waiting.done())
                await browser.action({"action": "click", "x": 60, "y": 90}, viewer="phone")
                await browser.action({"action": "text", "text": "manual"}, viewer="phone")
                await browser.action({"action": "scroll", "dy": 300}, viewer="phone")
                await browser.unsubscribe("phone")
                self.assertIsNone(lane.owner)
                await asyncio.wait_for(waiting, 3)
                await browser.action({"action": "new_tab", "url": url + "/second"}, sid="agent")
                self.assertEqual(len(lane.state()["tabs"]), 2)
                tab = lane.state()["tabs"][0]["id"]
                await browser.action({"action": "select_tab", "tab": tab}, sid="agent")
                self.assertEqual(lane.page.url, url + "/")
                screenshot = await browser.action({"action": "screenshot"}, sid="agent")
                self.assertTrue(screenshot["image"].startswith('/9j/'))
                snap = await browser.action({"action": "snapshot"}, sid="agent")
                alert_ref = next(e['ref'] for e in snap['elements'] if e['text'] == 'Alert')
                await asyncio.wait_for(browser.action({"action": "click", "ref": alert_ref}, sid="agent"), 3)
                self.assertEqual(lane.state()['dialog']['message'], 'Dialog test')
                await browser.action({"action": "dialog", "accept": True}, sid="agent")
                self.assertIsNone(lane.dialog)
                await browser.action({"action": "viewport", "width": 430}, sid="agent")
                self.assertEqual(lane.state()["width"], 430)
                self.assertEqual(lane.page.viewport_size["width"], 430)
                # Two agents of one shared chat use the chat's window one after another.
                browser.lane_of = lambda sid: "agent" if sid == "another-agent" else sid
                browser.agent_busy = lambda sid: True
                with self.assertRaises(ValueError):
                    await browser.action({"action": "snapshot", "wait_seconds": 0}, sid="another-agent")
                browser.agent_busy = lambda sid: False
                browser.stopped = True
                with self.assertRaises(ValueError):
                    await browser.action({"action": "snapshot"}, sid="agent")
                browser.stopped = False
                await browser.context.add_cookies([{"name": "session-test", "value": "persist", "url": url}])
                await browser.unsubscribe("desktop")
                await browser.close()
                await browser.action({"action": "navigate", "url": url}, sid="agent")
                self.assertEqual(await browser.lanes["agent"].page.evaluate("localStorage.getItem('persisted')"), "yes")
                self.assertTrue(any(c["name"] == "session-test" for c in await browser.context.cookies()))
                with self.assertRaises(ValueError):
                    await browser.action({"action": "navigate", "url": "file:///C:/Windows/win.ini"}, sid="agent")
            finally:
                await browser.close()
                await asyncio.to_thread(server.shutdown)
                server.server_close()

    async def test_chats_work_in_parallel_hidden_windows(self):
        with tempfile.TemporaryDirectory() as temp:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            browser = Browser(SimpleNamespace(data_dir=Path(temp), port=8787))
            browser.agent_busy = lambda sid: True
            url = f"http://127.0.0.1:{server.server_port}"
            try:
                await browser.subscribe("phone", "chat-a")
                await browser.action({"action": "navigate", "url": url}, sid="chat-a")
                # Manual control of chat A's window does not delay chat B.
                await browser.control("phone", True)
                paused = asyncio.create_task(browser.action({"action": "snapshot"}, sid="chat-a"))
                snap_b = await asyncio.wait_for(browser.action(
                    {"action": "navigate", "url": url + "/second", "wait_seconds": 0}, sid="chat-b"), 20)
                self.assertEqual(snap_b["url"], url + "/second")
                self.assertFalse(paused.done())
                await browser.control("phone", False)
                await asyncio.wait_for(paused, 5)
                lane_a, lane_b = browser.lanes["chat-a"], browser.lanes["chat-b"]
                self.assertIsNot(lane_a.page, lane_b.page)
                # Both windows run actions at the same time.
                started = time.monotonic()
                done = await asyncio.gather(*(browser.action({"action": "navigate", "url": f"{url}/{key}"}, sid=f"chat-{key}")
                                              for key in ("a", "b")))
                self.assertEqual([d["url"] for d in done], [url + "/a", url + "/b"])
                self.assertLess(time.monotonic() - started, 20)
                # Refs belong to one window.
                snap_a = await browser.action({"action": "snapshot"}, sid="chat-a")
                ref = next(e["ref"] for e in snap_a["elements"] if e["text"] == "Name")
                with self.assertRaises(BrowserError) as error:
                    await browser.action({"action": "fill", "ref": ref, "text": "wrong window"}, sid="chat-b")
                self.assertEqual(error.exception.code, "stale_ref")
                await browser.action({"action": "fill", "ref": ref, "text": "chat A"}, sid="chat-a")
                self.assertEqual(await lane_a.page.locator("#name").input_value(), "chat A")
                self.assertEqual(await lane_b.page.locator("#name").input_value(), "")
                # A popup opened by chat B becomes chat B's tab.
                snap_b = await browser.action({"action": "snapshot"}, sid="chat-b")
                popup = next(e["ref"] for e in snap_b["elements"] if e["text"] == "Popup")
                await browser.action({"action": "click", "ref": popup}, sid="chat-b")
                for _ in range(100):
                    if lane_b.url().endswith("/popup"):
                        break
                    await asyncio.sleep(.05)
                self.assertTrue(lane_b.url().endswith("/popup"))
                self.assertEqual(len(lane_b.state()["tabs"]), 2)
                self.assertEqual(len(lane_a.state()["tabs"]), 1)
                status = await browser.action({"action": "status"}, sid="chat-a")
                self.assertEqual((status["lane"], status["windows"]["open"]), ("chat-a", 2))
                if browser.mode() == "desktop" and os.name == "nt":
                    import ctypes
                    user32 = ctypes.WinDLL("user32")
                    self.assertEqual(len(browser.desktop.hidden), 2)
                    self.assertFalse(any(user32.IsWindowVisible(h) for h in browser.desktop.hidden.values()),
                                     "Chat windows must stay hidden, also after a popup")
                    self.assertNotEqual(browser.desktop.windows.owner(user32.GetForegroundWindow()),
                                        browser.desktop.process.pid, "Edge must not take the PC foreground")
                # Idle windows close; Edge keeps running with its hidden launch window.
                pages = [*lane_a.tabs.values(), *lane_b.tabs.values()]
                await browser.unsubscribe("phone")
                browser.finish("chat-a")
                browser.finish("chat-b")
                browser.agent_busy = lambda sid: False
                browser.window_idle_seconds = 0
                browser.reap()
                self.assertEqual(browser.lanes, {})
                for _ in range(100):
                    if all(page.is_closed() for page in pages):
                        break
                    await asyncio.sleep(.05)
                self.assertTrue(all(page.is_closed() for page in pages))
                self.assertFalse(browser.home.is_closed())
                again = await browser.action({"action": "navigate", "url": url}, sid="chat-a")
                self.assertEqual(again["url"], url + "/")
            finally:
                await browser.close()
                await asyncio.to_thread(server.shutdown)
                server.server_close()

    def test_stdio_mcp_handshake(self):
        script = Path(__file__).resolve().parents[1] / "app" / "browser_mcp.py"
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        result = subprocess.run([sys.executable, str(script)], input="\n".join(map(json.dumps, messages)) + "\n",
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(replies), 2)
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(replies[1]["result"]["tools"][0]["name"], "browser")


if __name__ == "__main__":
    unittest.main()
