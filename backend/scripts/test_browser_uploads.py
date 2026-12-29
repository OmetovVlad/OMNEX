"""Local-only upload regression through the actual stdio bridge and HTTP handler."""
import asyncio
import base64
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, Response

# `from app import main` in the fixture must never touch the production data folder.
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="webapp-test-data-"))

from app.browser import Browser, BrowserError
from app.config import Config
from app.codex import CodexWorker
from app.accounts import system_account
from app.runner import Worker

HTML = '''<!doctype html><title>Upload fixture</title>
<h1>Local media only</h1><input id="outside" type="file" accept="image/png">
<dialog open aria-label="Create carousel"><h2>Create carousel</h2>
<input id="carousel" aria-label="Carousel media" type="file" accept="image/png,image/jpeg" multiple hidden>
<input id="video" aria-label="Video media" type="file" accept="video/mp4" hidden>
<label>Caption<input id="caption"></label><section id="preview"></section></dialog>
<script>
document.querySelectorAll('input[type=file]').forEach(input => input.onchange = () => {
 const preview = document.querySelector('#preview'); preview.replaceChildren();
 for (const file of input.files) {
  const card = document.createElement('article'); card.textContent = file.name;
  const media = document.createElement(file.type.startsWith('video') ? 'video' : 'img');
  media.src = URL.createObjectURL(file); media.width = 80; card.append(media); preview.append(card);
 }
 input.replaceWith(input.cloneNode()); // platforms often recreate the upload input
});
</script>'''
def attach(browser, viewer, key):
    """A WebApp panel viewing a chat window, without starting Edge."""
    lane = browser._reserve(key)
    lane.viewers[viewer] = asyncio.Queue(maxsize=3)
    browser.viewer_lanes[viewer] = lane
    return lane


PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=')


def png(width, height):
    """A plain grey PNG of the given size."""
    chunk = lambda kind, data: struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    rows = (b'\0' + b'\x80' * width) * height
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


class UploadMCPTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='webapp-upload-')
        self.root = Path(self.temp.name)
        self.media = self.root / 'Медиа с пробелами'
        self.media.mkdir()
        self.first = self.media / '02 карточка.png'
        self.second = self.media / '01 карточка.png'
        for path in (self.first, self.second):
            path.write_bytes(PNG)
        self.video = self.media / 'готовый ролик.mp4'
        # This fixture checks file transfer; decoding is tested separately using ffmpeg.
        self.video.write_bytes(b'\x00\x00\x00\x18ftypmp42' + bytes(20))
        self.sock = socket.socket()
        self.sock.bind(('127.0.0.1', 0))
        self.port = self.sock.getsockname()[1]
        cfg = SimpleNamespace(data_dir=self.root, port=self.port, project_roots=(str(self.root),))
        cfg.path_allowed = lambda path: Config.path_allowed(cfg, path)
        self.browser = Browser(cfg)
        self.browser.agent_busy = lambda sid: True
        # Load production handler without starting production lifespan/schedules.
        from app.bootstrap import initialize
        from app.api.internal import browser_agent
        app = FastAPI()
        main = self.main = initialize(app)
        self.old_browser = main.browser
        main.browser = self.browser
        self.browser.report_result = self.old_browser.report_result
        main.mgr.workers['upload-fixture'] = SimpleNamespace(busy=True, queue=asyncio.Queue())
        app.post('/api/browser/agent')(browser_agent)
        app.get('/fixture')(lambda: HTMLResponse(HTML))
        self.served = png(300, 300)
        app.get('/served.png')(lambda: Response(self.served, media_type='image/png'))
        self.server = uvicorn.Server(uvicorn.Config(app, log_level='error', lifespan='off'))
        self.server_task = asyncio.create_task(self.server.serve(sockets=[self.sock]))
        while not self.server.started:
            await asyncio.sleep(0.01)
        self.url = f'http://127.0.0.1:{self.port}/fixture'
        self.config = self.browser.mcp_config('upload-fixture')

    async def asyncTearDown(self):
        await self.browser.close()
        self.server.should_exit = True
        await self.server_task
        self.main.browser = self.old_browser
        self.main.mgr.workers.pop('upload-fixture', None)
        self.temp.cleanup()

    async def rpc(self, method, params=None, *, sid=None):
        message = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}
        config = self.browser.mcp_config(sid) if sid else self.config
        proc = await asyncio.create_subprocess_exec(config['command'], *config['args'],
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={**os.environ, **config['env'], 'PYTHONUTF8': '1'})
        stdout, stderr = await asyncio.wait_for(proc.communicate((json.dumps(message)+'\n').encode()), 30)
        self.assertEqual(proc.returncode, 0, stderr.decode(errors='replace'))
        return json.loads(stdout)['result']

    async def call(self, action, *, sid=None, **kwargs):
        result = await self.rpc('tools/call', {'name': 'browser', 'arguments': {'action': action, **kwargs}}, sid=sid)
        if result['content'][0]['type'] == 'image':
            return result
        data = json.loads(result['content'][0]['text'])
        self.assertEqual(result['isError'], bool(data.get('error')))
        return data

    def page(self, sid='upload-fixture'):
        return self.browser.lanes[sid].page

    async def field(self, name):
        snap = await self.call('snapshot')
        target = next(f for f in snap['file_inputs'] if f['id'] == name)
        return snap, target

    async def test_real_mcp_upload_order_preview_stale_and_validation(self):
        tools = (await self.rpc('tools/list'))['tools']
        self.assertIn('upload_files', tools[0]['inputSchema']['properties']['action']['enum'])
        self.assertIn('paths', tools[0]['inputSchema']['properties'])
        snap = await self.call('navigate', url=self.url)
        self.assertEqual(len(snap['file_inputs']), 3)
        carousel = next(f for f in snap['file_inputs'] if f['id'] == 'carousel')
        self.assertTrue(carousel['hidden'])
        self.assertEqual(carousel['dialog'], {'label': 'Create carousel', 'active': True})
        result = await self.call('upload_files', ref=carousel['ref'], tab=snap['tab'], paths=[str(self.first), str(self.second)])
        self.assertEqual(result['status'], 'files_selected')
        self.assertEqual([f['name'] for f in result['files']], [self.first.name, self.second.name])
        self.assertEqual(result['files'][0]['size'], len(PNG))
        fresh = await self.call('snapshot')
        self.assertLess(fresh['text'].index(self.first.name), fresh['text'].index(self.second.name))
        self.assertFalse(next(f for f in fresh['file_inputs'] if f['id'] == 'outside')['files'])
        self.assertEqual(len(await self.page().locator('#preview img').all()), 2)
        await self.page().wait_for_function("[...document.querySelectorAll('#preview img')].every(e=>e.complete && e.naturalWidth > 0)")
        await self.call('fill', ref=next(e['ref'] for e in fresh['elements'] if e['text'] == 'Caption'), text='Verified caption')
        screenshot = await self.call('screenshot')
        self.assertGreater(len(screenshot['content'][0]['data']), 100)
        stale = await self.call('upload_files', ref=carousel['ref'], tab=snap['tab'], paths=[str(self.first)])
        self.assertEqual(stale['code'], 'stale_ref')
        # Single MP4, hidden input, same shared context and exact target.
        snap, video = await self.field('video')
        result = await self.call('upload_files', ref=video['ref'], tab=snap['tab'], paths=[str(self.video)])
        self.assertEqual(result['status'], 'files_selected')
        self.assertIn(self.video.name, (await self.call('snapshot'))['text'])
        cases = [
            ('outside', [str(self.first), str(self.second)], 'multiple_false'),
            ('outside', [str(self.video)], 'accept_mismatch'),
            ('carousel', [str(self.first), str(self.media / 'нет.png')], 'missing_file'),
            ('carousel', [str(Path(self.root.anchor) / 'closed.png')], 'forbidden_file'),
            ('carousel', ['relative.png'], 'invalid_paths'),
            ('carousel', [str(self.media)], 'not_file'),
        ]
        text = self.media / 'source.txt'; text.write_text('private')
        cases.append(('carousel', [str(text)], 'unsupported_type'))
        for name, paths, code in cases:
            with self.subTest(code=code):
                snap, field = await self.field(name)
                result = await self.call('upload_files', ref=field['ref'], tab=snap['tab'], paths=paths)
                self.assertEqual(result['code'], code)
                self.assertEqual(result['status'], 'not_performed')
                self.assertEqual(await self.page().locator('#outside').evaluate('e=>e.files.length'), 0)
        snap, field = await self.field('carousel')
        with patch.dict(os.environ, {'WEBAPP_BROWSER_MAX_FILE_BYTES': '1'}):
            result = await self.call('upload_files', tab=snap['tab'], ref=field['ref'], paths=[str(self.first)])
        self.assertEqual(result['code'], 'file_too_large')
        result = await self.call('upload_files', tab='wrong', ref=field['ref'], paths=[str(self.first)])
        self.assertEqual(result['code'], 'wrong_tab')
        # DOM replacement with no intervening snapshot must also be stale.
        await self.page().locator('#carousel').evaluate('e=>e.replaceWith(e.cloneNode())')
        # Even a replacement copying ref attributes must not receive the files.
        result = await self.call('upload_files', tab=snap['tab'], ref=field['ref'], paths=[str(self.first)])
        self.assertEqual(result['code'], 'stale_ref')
        # Source files are unchanged.
        self.assertEqual(self.first.read_bytes(), PNG)
        self.assertEqual(self.second.read_bytes(), PNG)

    async def test_save_image_writes_new_file_only_inside_allowed_roots(self):
        await self.call('navigate', url=self.url)
        # A generated picture shown twice from one blob:, a picture served by the site and an icon.
        await self.page().evaluate("""async () => {
          const c = document.createElement('canvas'); c.width = 300; c.height = 400;
          c.getContext('2d').fillRect(0,0,300,400);
          const blob = await new Promise(r => c.toBlob(r,'image/png')); const url = URL.createObjectURL(blob);
          const add = (src,alt) => new Promise(r => { const i = new Image(); i.onload = r; i.alt = alt; i.src = src; document.querySelector('dialog').append(i); });
          await add(url,'Generated'); await add(url,'Backdrop'); await add('/served.png','Served');
          c.width = c.height = 32; await add(c.toDataURL(),'Icon');
        }""")
        snap = await self.call('snapshot')
        self.assertEqual([(i['text'], i['width'], i['height']) for i in snap['images']],
                         [('Generated', 300, 400), ('Served', 300, 300)])
        generated, served = (i['ref'] for i in snap['images'])
        for ref, name, magic in ((generated, 'фото 1.png', b'\x89PNG'), (generated, 'photo.jpg', b'\xff\xd8\xff')):
            result = await self.call('save_image', ref=ref, path=str(self.media / name))
            self.assertEqual((result['status'], result['width'], result['height']), ('image_saved', 300, 400))
            self.assertTrue((self.media / name).read_bytes().startswith(magic))
            self.assertEqual(result['size'], (self.media / name).stat().st_size)
        # The file of the site is stored byte for byte.
        await self.call('save_image', ref=served, path=str(self.media / 'served.png'))
        self.assertEqual((self.media / 'served.png').read_bytes(), self.served)
        button = next(e['ref'] for e in snap['elements'] if e['text'] == 'Caption')
        for ref, path, code in [
            (generated, str(self.first), 'file_exists'),
            (generated, str(self.media / 'a.svg'), 'unsupported_type'),
            (generated, 'relative.png', 'invalid_paths'),
            (generated, str(self.media / 'нет' / 'a.png'), 'missing_folder'),
            (generated, str(Path(self.root.anchor) / 'closed.png'), 'forbidden_file'),
            (button, str(self.media / 'a.png'), 'not_image'),
            ('old-r1', str(self.media / 'a.png'), 'stale_ref'),
        ]:
            with self.subTest(code=code):
                result = await self.call('save_image', ref=ref, path=path)
                self.assertEqual((result['code'], result['status']), (code, 'not_performed'))
        self.assertEqual(self.first.read_bytes(), PNG)
        self.assertFalse((self.media / 'a.png').exists())
        await self.page().evaluate("document.querySelector('img[alt=Generated]').remove()")
        result = await self.call('save_image', ref=generated, path=str(self.media / 'a.png'))
        self.assertEqual(result['code'], 'stale_ref')

    async def test_unreadable_file_rejects_entire_batch_before_selection(self):
        await self.call('navigate', url=self.url)
        snap, field = await self.field('carousel')
        original = Path.open
        def read_denied(path, *args, **kwargs):
            if path == self.second:
                raise PermissionError('fixture')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', read_denied):
            result = await self.call('upload_files', ref=field['ref'], tab=snap['tab'], paths=[str(self.first), str(self.second)])
        self.assertEqual(result['code'], 'unreadable_file')
        self.assertEqual(await self.page().locator('#carousel').evaluate('e=>e.files.length'), 0)

    @unittest.skipUnless(os.name == 'nt', 'Windows junctions')
    async def test_windows_junction_allowed_root_and_escape_denied(self):
        outside = tempfile.TemporaryDirectory(prefix='webapp-outside-')
        try:
            outer = Path(outside.name)
            (outer / 'media.png').write_bytes(PNG)
            junction = self.root / 'junction с пробелами'
            # One native shell, explicitly scoped creation; no recursive deletion.
            result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(junction), str(outer)], capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            await self.call('navigate', url=self.url)
            snap, field = await self.field('carousel')
            blocked = await self.call('upload_files', tab=snap['tab'], ref=field['ref'], paths=[str(junction / 'media.png')])
            self.assertEqual(blocked['code'], 'forbidden_file')
            # Explicitly allowed junction roots resolve to the real target too.
            self.browser.cfg.project_roots += (str(junction),)
            result = await self.call('upload_files', tab=snap['tab'], ref=field['ref'], paths=[str(junction / 'media.png')])
            self.assertEqual(result['status'], 'files_selected')
            junction.rmdir()  # removes junction only, never its target
        finally:
            outside.cleanup()

    async def test_unknown_outcome_and_manual_resume_require_snapshot(self):
        await self.call('navigate', url=self.url)
        snap, field = await self.field('carousel')
        from playwright.async_api import ElementHandle
        with patch.object(ElementHandle, 'set_input_files', new=AsyncMock(side_effect=TimeoutError)) as upload:
            result = await self.call('upload_files', tab=snap['tab'], ref=field['ref'], paths=[str(self.first)])
            self.assertEqual(result['status'], 'outcome_unknown')
            self.assertEqual(upload.await_count, 1)
        attach(self.browser, 'human', 'upload-fixture')
        await self.browser.control('human', True)
        pending = asyncio.create_task(self.call('fill', ref='old', text='must not type'))
        await asyncio.sleep(.15)
        self.assertFalse(pending.done())
        self.assertEqual((await self.call('status'))['waiting'][0]['reason'], 'manual')
        await self.browser.control('human', False)
        self.assertEqual((await pending)['code'], 'snapshot_required')
        self.assertEqual(await self.page().locator('#caption').input_value(), '')
        await self.call('snapshot')
        self.assertEqual((await self.call('release'))['status'], 'released')
        self.assertIsNone(self.browser.lanes['upload-fixture'].agent_sid)

    async def test_report_result_uses_structured_contract_without_browser_ownership(self):
        # A Claude job run: report_result is stored in the run record of the WebApp job.
        jobs = self.main.jobs['claude']
        task = {'id': 'local-fixture', 'name': 'Fixture', 'runs': [{'at': 0, 'sid': 'upload-fixture', 'status': 'started'}]}
        jobs.tasks.append(task)
        self.addCleanup(jobs.tasks.remove, task)
        save = patch.object(jobs, '_save').start()
        self.addCleanup(patch.stopall)
        attach(self.browser, 'human', 'upload-fixture')
        await self.browser.control('human', True)
        result = await self.call('report_result', outcome='blocked', summary='Manual login required')
        self.assertEqual(result['task_result']['outcome'], 'blocked')
        self.assertEqual(task['runs'][0]['task_result']['summary'], 'Manual login required')
        save.assert_called_once()
        self.assertIsNone(self.browser.lanes['upload-fixture'].agent_sid)
        invalid = await self.call('report_result', outcome='completed')
        self.assertEqual(invalid['code'], 'invalid_result')
        retry = await self.call('report_result', outcome='partial', summary='Article waiting; independent reply completed',
                                retryable=True, retry_reason='browser_busy', retry_scope='article')
        self.assertTrue(retry['task_result']['retryable'])
        self.assertEqual(retry['task_result']['retry_scope'], 'article')
        invalid = await self.call('report_result', outcome='completed', summary='Done',
                                  retryable=True, retry_reason='browser_busy')
        self.assertEqual(invalid['code'], 'invalid_result')
        task['runs'][0]['sid'] = 'another-run'
        invalid = await self.call('report_result', outcome='completed', summary='claim')
        self.assertEqual(invalid['code'], 'not_a_job')
        await self.browser.control('human', False)

    async def test_two_chats_use_separate_windows_in_parallel(self):
        self.main.mgr.workers['second-chat'] = SimpleNamespace(busy=True, queue=asyncio.Queue())
        try:
            await self.call('navigate', url=self.url)
            attach(self.browser, 'human', 'upload-fixture')
            await self.browser.control('human', True)
            paused = asyncio.create_task(self.call('snapshot'))
            other = await asyncio.wait_for(self.call('navigate', sid='second-chat', url=self.url + '?other',
                                                     wait_seconds=0), 30)
            self.assertEqual(other['url'], self.url + '?other')
            self.assertFalse(paused.done())
            state = await self.call('status', sid='second-chat')
            self.assertEqual((state['lane'], state['agent_sid'], state['waiting']), ('second-chat', 'second-chat', []))
            self.assertEqual({w['id'] for w in state['windows']['lanes']}, {'upload-fixture', 'second-chat'})
            self.assertEqual((await self.call('status'))['waiting'][0]['reason'], 'manual')
            await self.browser.control('human', False)
            self.assertEqual((await paused)['url'], self.url)
            self.assertIsNot(self.page(), self.page('second-chat'))
        finally:
            self.browser.finish('second-chat')
            self.main.mgr.workers.pop('second-chat', None)

    async def test_same_chat_agents_wait_release_and_stop(self):
        second = SimpleNamespace(busy=True, queue=asyncio.Queue(), proc=None, sid='second-fixture',
                                 mgr=SimpleNamespace(browser=self.browser))
        self.main.mgr.workers[second.sid] = second
        self.browser.lane_of = lambda sid: 'shared-chat'  # Claude and Codex of one shared chat
        waiters = lambda: self.browser.lanes['shared-chat'].waiters if 'shared-chat' in self.browser.lanes else []
        pending = None
        try:
            await self.call('navigate', url=self.url)
            pending = asyncio.create_task(self.call('snapshot', sid=second.sid, wait_seconds=5))
            for _ in range(100):
                if waiters():
                    break
                await asyncio.sleep(.01)
            state = await self.call('status')
            self.assertEqual(state['waiting'][0]['sid'], second.sid)
            self.assertEqual(state['agent_sid'], 'upload-fixture')
            self.assertFalse(pending.done())
            await self.call('release')
            self.assertEqual((await pending)['url'], self.url)
            self.assertEqual(self.browser.lanes['shared-chat'].agent_sid, second.sid)
            await self.call('release', sid=second.sid)
            await self.call('snapshot')
            pending = asyncio.create_task(self.call('snapshot', sid=second.sid, wait_seconds=5))
            for _ in range(100):
                if waiters():
                    break
                await asyncio.sleep(.01)
            await CodexWorker.stop(second)
            self.assertEqual((await pending)['code'], 'cancelled')
            self.assertEqual(self.browser.lanes['shared-chat'].agent_sid, 'upload-fixture')
        finally:
            self.browser.finish(second.sid)
            if pending and not pending.done():
                await pending
            self.main.mgr.workers.pop(second.sid, None)


class BrowserQueueTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.browser = Browser(SimpleNamespace(data_dir=Path(self.temp.name), port=1))
        self.browser.agent_busy = lambda sid: True
        self.browser.lane_of = lambda sid: 'chat'  # agents of one shared chat share its window

    async def asyncTearDown(self):
        await self.browser.close()
        self.temp.cleanup()

    async def test_idle_manual_control_releases_queue_without_replaying_old_action(self):
        browser = self.browser
        browser.manual_idle_seconds = .08
        lane = attach(browser, 'human', 'chat')
        browser.observed_generation['job'] = (lane, lane.manual_generation)
        await browser.control('human', True)
        waiting = asyncio.create_task(browser.action({'action': 'fill', 'ref': 'old', 'text': 'never type',
                                                       'wait_seconds': 1}, sid='job'))
        with self.assertRaises(BrowserError) as error:
            await asyncio.wait_for(waiting, 1)
        self.assertEqual(error.exception.code, 'snapshot_required')
        self.assertIsNone(lane.owner)
        self.assertIsNone(lane.manual_expires_at)

    async def test_real_activity_renews_manual_lease_other_viewers_cannot_renew_it(self):
        browser = self.browser
        browser.manual_idle_seconds = .12
        lane = attach(browser, 'human', 'chat')
        attach(browser, 'spectator', 'chat')
        await browser.control('human', True)
        old_activity = lane._manual_activity
        await asyncio.sleep(.07)
        await browser.activity('human')
        await lane.expire_manual('human', old_activity)  # stale timer cannot steal active control
        self.assertEqual(lane.owner, 'human')
        await asyncio.sleep(.07)
        await browser.activity('spectator')
        self.assertEqual(lane.owner, 'human')
        await asyncio.sleep(.08)
        self.assertIsNone(lane.owner)

    async def test_close_cancels_manual_timer(self):
        lane = attach(self.browser, 'human', 'chat')
        await self.browser.control('human', True)
        handle = lane._manual_timer
        await self.browser.close()
        self.assertTrue(handle.cancelled())
        self.assertIsNone(lane.manual_expires_at)
        self.assertIs(self.browser.lanes['chat'], lane)  # a watched window stays for its panel

    async def test_fifo_cancellation_timeout_and_crash_recovery(self):
        browser = self.browser
        lane, _ = await browser._acquire('owner', 1)
        second = asyncio.create_task(browser._acquire('second', 2))
        third = asyncio.create_task(browser._acquire('third', 2))
        await asyncio.sleep(.03)
        self.assertEqual([w['sid'] for w in browser.state()['waiting']], ['second', 'third'])
        with self.assertRaises(BrowserError) as error:
            await browser._acquire('timeout', 0)
        self.assertEqual(error.exception.code, 'browser_wait_timeout')
        browser.finish('second')
        with self.assertRaises(BrowserError) as error:
            await second
        self.assertEqual(error.exception.code, 'cancelled')
        self.assertEqual(lane.agent_sid, 'owner')
        browser.finish('owner')
        await third
        self.assertEqual(lane.agent_sid, 'third')
        fourth = asyncio.create_task(browser._acquire('fourth', 2))
        fifth = asyncio.create_task(browser._acquire('fifth', 2))
        await asyncio.sleep(.03)
        browser.finish('third')
        await fourth
        self.assertFalse(fifth.done())
        browser.finish('fourth')
        await fifth
        browser.agent_busy = lambda sid: False  # crashed owner, missed callback
        await browser._acquire('recovered', 1)
        self.assertEqual(lane.agent_sid, 'recovered')

    async def test_manual_request_has_priority_over_queued_agent(self):
        browser = self.browser
        lane, _ = await browser._acquire('owner', 1)
        attach(browser, 'human', 'chat')
        waiting = asyncio.create_task(browser._acquire('queued', 2))
        await asyncio.sleep(.03)
        await lane.lock.acquire()
        human = asyncio.create_task(browser.control('human', True))
        await asyncio.sleep(.03)
        browser.finish('owner')
        lane.lock.release()
        await human
        await asyncio.sleep(.03)
        self.assertFalse(waiting.done())
        self.assertEqual(lane.owner, 'human')
        self.assertIsNone(lane.agent_sid)
        await browser.control('human', False)
        await waiting
        self.assertEqual(lane.agent_sid, 'queued')

    async def test_other_chats_do_not_wait_for_a_busy_window(self):
        browser = self.browser
        browser.lane_of = lambda sid: sid
        lane, _ = await browser._acquire('chat-a', 1)
        attach(browser, 'human', 'chat-a')
        await browser.control('human', True)  # the user paused chat A's window
        other, _ = await asyncio.wait_for(browser._acquire('chat-b', 0), .5)
        self.assertIsNot(other, lane)
        self.assertEqual((lane.agent_sid, other.agent_sid), ('chat-a', 'chat-b'))
        self.assertEqual(browser.state()['waiting'], [])
        self.assertEqual(browser.status('chat-a')['agent_sid'], 'chat-a')
        self.assertEqual(browser.status('chat-b')['lane'], 'chat-b')

    async def test_window_limit_closes_idle_window_and_queues_when_all_busy(self):
        browser = self.browser
        browser.lane_of = lambda sid: sid
        browser.max_windows = 2
        busy = {'a', 'b'}
        browser.agent_busy = lambda sid: sid in busy
        await browser._acquire('a', 1)
        await browser._acquire('b', 1)
        waiting = asyncio.create_task(browser._acquire('c', 2))
        await asyncio.sleep(.05)
        self.assertEqual([(w['sid'], w['lane'], w['reason']) for w in browser.state()['waiting']],
                         [('c', 'c', 'windows_full')])
        self.assertFalse(waiting.done())
        with self.assertRaises(BrowserError) as error:
            await browser._acquire('d', 0)
        self.assertEqual(error.exception.code, 'browser_wait_timeout')
        busy.discard('a')  # chat A finished its turn; its window is now idle
        browser.finish('a')
        lane, _ = await asyncio.wait_for(waiting, 1)
        self.assertEqual(lane.key, 'c')
        self.assertEqual(set(browser.lanes), {'b', 'c'})
        # Idle windows close after the timeout; busy and watched windows stay.
        attach(browser, 'human', 'c')
        browser.finish('c')
        browser.window_idle_seconds = 0
        browser.reap()
        self.assertEqual(set(browser.lanes), {'b', 'c'})
        busy.clear()
        await browser.unsubscribe('human')
        browser.reap()
        self.assertEqual(browser.lanes, {})

    async def test_turn_end_and_error_release_for_both_engines(self):
        for worker_type in (Worker, CodexWorker):
            with self.subTest(engine=worker_type.__name__):
                lane, _ = await self.browser._acquire('owner', 1)
                waiting = asyncio.create_task(self.browser._acquire('next', 2))
                await asyncio.sleep(.03)
                worker = SimpleNamespace(sid='owner', mgr=SimpleNamespace(browser=self.browser, publish_all=Mock()),
                    busy=True, idle=asyncio.Event(), _emit=Mock(), state=Mock(return_value={}))
                worker_type._set_busy(worker, False)
                await waiting
                self.assertEqual(lane.agent_sid, 'next')
                self.browser.finish('next')

    async def test_codex_turn_exception_runs_cleanup_and_releases_waiters(self):
        mgr = SimpleNamespace(cfg=SimpleNamespace(idle_timeout=.05), browser=self.browser,
            account_for=lambda *args: system_account("codex"), accounts=Mock(), codex_limits=Mock(), codex=Mock(),
            publish_all=Mock(), publish=Mock(), worker_done=Mock())
        worker = CodexWorker(mgr, 'crash-owner', {'cwd': self.temp.name, 'items': []})
        async def fail_turn(*args):
            await self.browser._acquire('crash-owner', 1)
            raise RuntimeError('fixture failure')
        worker._turn = fail_turn
        worker.queue.put_nowait(('local fixture', []))
        with self.assertLogs('app.codex', level='ERROR'):
            await worker.task
        self.assertIsNone(self.browser.lanes['chat'].agent_sid)
        self.assertTrue(any(item['kind'] == 'error' for item in worker.items))
        await self.browser._acquire('next', 0)

    def test_cli_injects_schema_bridge_and_scoped_permission_without_disabling_sandbox(self):
        worker = CodexWorker.__new__(CodexWorker)
        worker.sid, worker.cwd, worker.data = 'fixture', self.temp.name, {}
        worker.mgr = SimpleNamespace(browser=self.browser, prefs=SimpleNamespace(
            get=lambda sid: {'mode': 'acceptEdits', 'model': 'default', 'effort': None}))
        with patch("app.codex.cli_binary", return_value="codex"):
            args = worker._args([])
        self.assertIn('workspace-write', args)
        self.assertNotIn('--dangerously-bypass-approvals-and-sandbox', args)
        self.assertIn('mcp_servers.webapp_browser.tools.browser.approval_mode="approve"', args)
        self.assertTrue(any('browser_mcp.py' in arg for arg in args))


if __name__ == '__main__':
    unittest.main()
