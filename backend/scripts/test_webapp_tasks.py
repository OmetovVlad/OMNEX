"""Scheduler regressions; no CLI processes or live model requests."""
import asyncio
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import os

# `from app import main` below must never touch the production data folder.
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="webapp-test-data-"))

from app.webapp_tasks import WebAppTasks
from app.codex import Store
from app.config import Config
from app.runner import Manager


class TasksTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg = SimpleNamespace(data_dir=self.root, path_allowed=lambda p: p == str(self.root))
        self.mgr = SimpleNamespace(workers={}, codex=Mock(), prefs=Mock(), send=AsyncMock(), publish_all=Mock(),
                                   bind_default=Mock())
        self.mgr.codex.get.return_value = {"items": []}
        self.jobs = WebAppTasks(self.cfg, self.mgr, 'codex')

    def create(self, **patch):
        return self.jobs.create({"name": "Review", "cwd": str(self.root), "prompt": "Review the project",
                                 "schedule": {"kind": "daily", "time": "09:00"}, **patch})

    async def test_due_run_is_codex_persisted_and_not_repeated(self):
        tid = self.create()
        self.jobs.get(tid)["next_run"] = time.time() - 30
        await self.jobs.tick()
        await self.jobs.tick()
        self.mgr.send.assert_awaited_once()
        sid = self.mgr.send.call_args.args[0]
        self.mgr.codex.create.assert_called_once_with(sid, str(self.root))
        self.mgr.prefs.set.assert_called_once_with(sid, mode="acceptEdits", model="default")
        restored = WebAppTasks(self.cfg, self.mgr, 'codex').get(tid)
        self.assertEqual(restored["runs"][0]["sid"], sid)
        self.assertGreater(restored["next_run"], time.time())

    async def test_one_off_disables_and_can_be_edited_after_run(self):
        at = (datetime.now() + timedelta(minutes=3)).isoformat(timespec="minutes")
        tid = self.create(schedule={"kind": "once", "at": at})
        with patch("app.webapp_tasks.time.time", return_value=datetime.fromisoformat(at).timestamp() + 60):
            await self.jobs.tick()
            self.jobs.update(tid, {"name": "Finished task", "schedule": {"kind": "once", "at": at}})
            with self.assertRaises(ValueError):
                self.jobs.update(tid, {"enabled": True})
        self.assertFalse(self.jobs.get(tid)["enabled"])
        self.assertIsNone(self.jobs.get(tid)["next_run"])
        await self.jobs.tick()
        self.mgr.send.assert_awaited_once()

    async def test_manual_run_keeps_schedule_and_prevents_overlap(self):
        tid = self.create(enabled=False)
        sid = await self.jobs.run(tid)
        self.assertFalse(self.jobs.get(tid)["enabled"])
        self.assertIsNone(self.jobs.get(tid)["next_run"])
        self.mgr.workers[sid] = SimpleNamespace(busy=True, queue=asyncio.Queue(), items=[])
        with self.assertRaises(ValueError):
            await self.jobs.run(tid)
        self.assertEqual(self.jobs.list()["tasks"][0]["runs"][0]["status"], "running")
        self.mgr.workers[sid].busy = False
        self.mgr.workers[sid].items = [{"kind": "result", "is_error": False}]
        self.assertEqual(self.jobs.list()["tasks"][0]["runs"][0]["status"], "ok")

    async def test_missed_runs_coalesce_and_busy_task_waits(self):
        tid = self.create(schedule={"kind": "minutes", "every": 5})
        sid = await self.jobs.run(tid)
        self.jobs.get(tid)["next_run"] = time.time() - 86400
        self.mgr.workers[sid] = SimpleNamespace(busy=True, queue=asyncio.Queue())
        await self.jobs.tick()
        self.mgr.send.assert_awaited_once()
        self.mgr.workers.clear()
        await self.jobs.tick()
        await self.jobs.tick()
        self.assertEqual(self.mgr.send.await_count, 2)

    async def test_folder_rechecked_and_failure_disables_task(self):
        tid = self.create()
        self.jobs.get(tid)["next_run"] = time.time() - 1
        self.cfg.path_allowed = lambda p: False
        with self.assertLogs("app.webapp_tasks", level="ERROR"):
            await self.jobs.tick()
        self.mgr.send.assert_not_awaited()
        task = self.jobs.get(tid)
        self.assertFalse(task["enabled"])
        self.assertEqual(task["runs"][0]["status"], "error")
        self.assertIsNone(task["runs"][0]["sid"])

    async def test_launch_failure_retains_history_without_retry(self):
        tid = self.create()
        self.jobs.get(tid)["next_run"] = time.time() - 1
        self.mgr.send.side_effect = ValueError("CLI unavailable")
        with self.assertLogs("app.webapp_tasks", level="ERROR"):
            await self.jobs.tick()
        await self.jobs.tick()
        self.assertEqual(len(self.jobs.get(tid)["runs"]), 1)
        self.assertEqual(self.jobs.get(tid)["runs"][0]["status"], "error")
        self.mgr.send.assert_awaited_once()

    async def test_validation_update_and_delete(self):
        with self.assertRaises(ValueError):
            self.create(mode="default")
        with self.assertRaises(ValueError):
            self.create(prompt=" ")
        with self.assertRaises(ValueError):
            self.create(schedule={"kind": "cron", "expr": "invalid"})
        tid = self.create()
        self.jobs.update(tid, {"model": "custom-codex", "enabled": False})
        restored = WebAppTasks(self.cfg, self.mgr, 'codex')
        self.assertEqual(restored.get(tid)["model"], "custom-codex")
        self.assertIsNone(restored.get(tid)["next_run"])
        self.jobs.update(tid, {"enabled": True})
        self.assertGreater(self.jobs.get(tid)["next_run"], time.time())
        self.jobs.delete(tid)
        self.assertEqual(WebAppTasks(self.cfg, self.mgr, 'codex').list()["tasks"], [])

    async def test_run_sessions_link_to_their_job_until_it_is_deleted(self):
        tid = self.create()
        sid = await self.jobs.run(tid)
        link = {"id": tid, "engine": "codex", "name": "Review"}
        # запуск из истории и старая сессия, выпавшая из истории, но помеченная job_id
        old = {"id": "old-run", "job_id": tid}
        links = self.jobs.run_links([old, {"id": "chat", "job_id": None}])
        self.assertEqual(links, {sid: link, "old-run": link})
        self.jobs.delete(tid)
        self.assertEqual(self.jobs.run_links([old]), {})

    async def test_task_outcome_is_structured_and_independent_of_process(self):
        tid = self.create()
        sid = await self.jobs.run(tid)
        self.assertIn('report_result', self.mgr.send.call_args.args[1])
        self.mgr.codex.get.return_value = {
            'items': [{'kind': 'text', 'text': 'Не удалось: браузер занят'}, {'kind': 'result', 'is_error': False}]
        }
        run = self.jobs.list()['tasks'][0]['runs'][0]
        self.assertEqual(run['status'], 'ok')  # backward compatible process status
        self.assertEqual(run['process_status'], 'ok')
        self.assertEqual(run['task_status'], 'unreported')
        self.mgr.codex.get.return_value['task_result'] = {'outcome': 'blocked', 'summary': 'Login required'}
        run = self.jobs.list()['tasks'][0]['runs'][0]
        self.assertEqual(run['task_status'], 'blocked')
        self.assertEqual(run['process_status'], 'ok')
        self.mgr.codex.get.return_value['items'].append({'kind': 'error', 'text': 'process failed'})
        run = self.jobs.list()['tasks'][0]['runs'][0]
        self.assertEqual(run['process_status'], 'error')
        self.assertEqual(run['task_status'], 'blocked')

    async def test_structured_report_survives_worker_exit_and_history_reload(self):
        self.mgr.codex = Store(self.root)
        tid = self.create()
        sid = await self.jobs.run(tid)
        data = self.mgr.codex.get(sid)
        self.assertEqual(data['job_id'], tid)
        data['items'].append({'kind': 'result', 'is_error': False})
        self.mgr.codex.save(data)  # the Codex worker persists its turn itself
        worker = SimpleNamespace(data=data, busy=False, queue=asyncio.Queue(), items=data['items'],
                                 _save=lambda: self.mgr.codex.save(data))
        self.mgr.workers[sid] = worker
        from app import main
        with patch.object(main, 'jobs', {'codex': self.jobs}):
            main.report_job_result(sid, {'outcome': 'blocked', 'summary': 'Required login unavailable'})
        self.mgr.workers.clear()
        run = WebAppTasks(self.cfg, self.mgr, 'codex').list()['tasks'][0]['runs'][0]
        self.assertEqual(run['process_status'], 'ok')
        self.assertEqual(run['task_status'], 'blocked')
        self.assertEqual(run['task_result']['summary'], 'Required login unavailable')

    def retry_task(self):
        self.mgr.codex = Store(self.root)
        return self.create(retry_policy={'delays_seconds': [300, 900, 1800],
                                        'utc_offset_minutes': 420, 'cutoff_hour': 23})

    def finish_run(self, sid, at, **patch):
        data = self.mgr.codex.get(sid)
        data['items'] = [{'kind': 'result', 'is_error': False}]
        data['task_result'] = {'outcome': 'blocked', 'summary': 'Temporary browser wait', 'at': at,
                               'retryable': True, 'retry_reason': 'browser_busy', 'retry_scope': 'article', **patch}
        self.mgr.codex.save(data)

    async def test_retry_delays_limits_persistence_and_original_scope(self):
        tid = self.retry_task()
        now = datetime(2026, 11, 17, 3, tzinfo=timezone.utc).timestamp()
        with patch('app.webapp_tasks.time.time', return_value=now):
            sid = await self.jobs.run(tid)
        normal_next = self.jobs.get(tid)['next_run']
        for attempt, delay in enumerate([300, 900, 1800], 1):
            self.finish_run(sid, now)
            with patch('app.webapp_tasks.time.time', return_value=now):
                await self.jobs.tick()
            task = self.jobs.get(tid)
            self.assertEqual(task['retry']['at'], now + delay)
            self.assertEqual(task['retry']['attempt'], attempt)
            # Persisted retries survive a backend restart.
            self.jobs = WebAppTasks(self.cfg, self.mgr, 'codex')
            with patch('app.webapp_tasks.time.time', return_value=now + delay - 1):
                await self.jobs.tick()
            self.assertEqual(self.mgr.send.await_count, attempt)
            now += delay
            with patch('app.webapp_tasks.time.time', return_value=now):
                await self.jobs.tick()
                await self.jobs.tick()
            sid = self.jobs.get(tid)['runs'][0]['sid']
            self.assertEqual(self.mgr.send.await_count, attempt + 1)
            self.assertEqual(self.jobs.get(tid)['next_run'], normal_next)
            self.assertIn('Scope: article', self.mgr.send.call_args.args[1])
            self.assertIn('including publications whose local commit failed', self.mgr.send.call_args.args[1])
        self.finish_run(sid, now)
        with patch('app.webapp_tasks.time.time', return_value=now + 4000):
            await self.jobs.tick()
        self.assertNotIn('retry', self.jobs.get(tid))
        self.assertEqual(self.jobs.get(tid)['runs'][0]['retry_state'], 'exhausted')
        self.assertEqual(self.mgr.send.await_count, 4)

    async def test_no_retry_for_human_block_completed_or_unreported_failure(self):
        for result in ({'retryable': False, 'summary': 'Captcha required'},
                       {'outcome': 'completed'}, {'retry_reason': 'permission_denied'}):
            with self.subTest(result=result):
                tid = self.retry_task()
                sid = await self.jobs.run(tid)
                self.finish_run(sid, time.time(), **result)
                await self.jobs.tick()
                self.assertNotIn('retry', self.jobs.get(tid))
                self.jobs.update(tid, {'enabled': False})

    async def test_retry_never_crosses_day_and_disable_cancels_pending(self):
        tid = self.retry_task()
        # 22:59 in Tomsk: the five-minute retry would cross the 23:00 cutoff.
        now = datetime(2026, 11, 17, 15, 59, tzinfo=timezone.utc).timestamp()
        with patch('app.webapp_tasks.time.time', return_value=now):
            sid = await self.jobs.run(tid)
            self.finish_run(sid, now)
            await self.jobs.tick()
        self.assertNotIn('retry', self.jobs.get(tid))
        self.assertEqual(self.jobs.get(tid)['runs'][0]['retry_state'], 'expired')
        now -= 3600
        with patch('app.webapp_tasks.time.time', return_value=now):
            sid = await self.jobs.run(tid)
            self.finish_run(sid, now)
            await self.jobs.tick()
        self.assertIn('retry', self.jobs.get(tid))
        self.jobs.update(tid, {'enabled': False})
        self.assertNotIn('retry', WebAppTasks(self.cfg, self.mgr, 'codex').get(tid))

    async def test_busy_task_waits_and_regular_run_supersedes_retry(self):
        tid = self.retry_task()
        now = datetime(2026, 11, 17, 3, tzinfo=timezone.utc).timestamp()
        with patch('app.webapp_tasks.time.time', return_value=now):
            sid = await self.jobs.run(tid)
            self.finish_run(sid, now)
            self.mgr.workers[sid] = SimpleNamespace(busy=True, queue=asyncio.Queue())
            await self.jobs.tick()
            self.assertNotIn('retry', self.jobs.get(tid))
            self.mgr.workers.clear()
            await self.jobs.tick()
        self.jobs.get(tid)['next_run'] = now + 300
        with patch('app.webapp_tasks.time.time', return_value=now + 300):
            await self.jobs.tick()
            await self.jobs.tick()
        self.assertEqual(self.mgr.send.await_count, 2)
        self.assertNotIn('retry', self.jobs.get(tid))
        self.assertNotIn('retry_of', self.jobs.get(tid)['runs'][0])
        self.assertEqual(self.jobs.get(tid)['runs'][1]['retry_state'], 'superseded')

    async def test_pending_retry_expires_after_offline_night_and_result_stays_frozen(self):
        tid = self.retry_task()
        now = datetime(2026, 11, 17, 3, tzinfo=timezone.utc).timestamp()
        with patch('app.webapp_tasks.time.time', return_value=now):
            sid = await self.jobs.run(tid)
            self.finish_run(sid, now)
            await self.jobs.tick()
        self.finish_run(sid, now + 60, outcome='completed', summary='Later unrelated chat turn')
        # Subsequent chat messages cannot rewrite the task occurrence's recorded outcome.
        self.assertEqual(self.jobs.list()['tasks'][0]['runs'][0]['task_status'], 'blocked')
        self.jobs = WebAppTasks(self.cfg, self.mgr, 'codex')
        self.jobs.get(tid)['next_run'] = now + 2 * 86400
        with patch('app.webapp_tasks.time.time', return_value=now + 86400):
            await self.jobs.tick()
        self.assertNotIn('retry', self.jobs.get(tid))
        self.assertEqual(self.jobs.get(tid)['runs'][0]['retry_state'], 'expired')
        self.mgr.send.assert_awaited_once()

    def test_retry_policy_validation(self):
        for policy in ({'delays_seconds': [1]}, {'delays_seconds': [300] * 4},
                       {'delays_seconds': [True]}, {'delays_seconds': [300], 'cutoff_hour': 25}):
            with self.assertRaises(ValueError):
                self.create(retry_policy=policy)


class ClaudeTasksTests(unittest.IsolatedAsyncioTestCase):
    """Claude jobs: the same scheduler, but sessions live in Claude Code CLI transcripts."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cfg = SimpleNamespace(data_dir=self.root, path_allowed=lambda p: p == str(self.root))
        self.mgr = SimpleNamespace(workers={}, codex=Mock(), prefs=Mock(), send=AsyncMock(), publish_all=Mock(),
                                   bind_default=Mock())
        self.jobs = WebAppTasks(self.cfg, self.mgr, 'claude')

    def create(self, **patch):
        return self.jobs.create({'name': 'Digest', 'cwd': str(self.root), 'prompt': 'Summarize logs',
                                 'schedule': {'kind': 'daily', 'time': '09:00'}, **patch})

    def finish(self, sid, is_error=False):
        self.mgr.workers[sid] = SimpleNamespace(busy=False, queue=asyncio.Queue(),
                                                items=[{'kind': 'result', 'is_error': is_error}])

    def report(self, sid, **command):
        from app import main
        with patch.object(main, 'jobs', {'claude': self.jobs}):
            return main.report_job_result(sid, {'outcome': 'blocked', 'summary': 'Browser busy', **command})

    async def test_due_run_starts_claude_session_with_contract(self):
        tid = self.create(mode='default', model='opus')
        self.jobs.get(tid)['next_run'] = time.time() - 30
        await self.jobs.tick()
        await self.jobs.tick()
        self.mgr.send.assert_awaited_once()
        sid, prompt, cwd = self.mgr.send.call_args.args
        self.assertEqual(cwd, str(self.root))
        self.assertIn('report_result', prompt)
        self.mgr.codex.create.assert_not_called()
        self.mgr.bind_default.assert_called_once_with(sid, 'claude', None)
        self.mgr.prefs.set.assert_called_once_with(sid, mode='default', model='opus')
        self.assertEqual((self.root / 'claude-jobs.json').exists(), True)
        self.assertEqual(self.jobs.list()['engine'], 'claude')
        self.assertEqual(self.jobs.run_links(), {sid: {'id': tid, 'engine': 'claude', 'name': 'Digest'}})

    def test_claude_modes(self):
        with self.assertRaises(ValueError):
            self.create(mode='never')
        self.assertTrue(self.create(mode='default'))

    async def test_process_status_survives_worker_exit(self):
        tid = self.create(enabled=False)
        sid = await self.jobs.run(tid)
        self.mgr.workers[sid] = SimpleNamespace(busy=True, queue=asyncio.Queue(), items=[])
        await self.jobs.tick()
        self.assertEqual(self.jobs.list()['tasks'][0]['runs'][0]['status'], 'running')
        self.finish(sid, is_error=True)
        await self.jobs.tick()  # disabled jobs are settled too
        self.mgr.workers.clear()  # Claude worker closed after idle
        run = WebAppTasks(self.cfg, self.mgr, 'claude').list()['tasks'][0]['runs'][0]
        self.assertEqual(run['process_status'], 'error')

    async def test_unsettled_run_without_worker_is_interrupted(self):
        tid = self.create()
        await self.jobs.run(tid)
        run = self.jobs.list()['tasks'][0]['runs'][0]
        self.assertEqual(run['process_status'], 'interrupted')
        self.assertEqual(run['task_status'], 'unreported')

    async def test_report_result_is_stored_in_run_and_drives_retry(self):
        tid = self.create(retry_policy={'delays_seconds': [300], 'utc_offset_minutes': 0, 'cutoff_hour': 24})
        now = datetime(2026, 11, 17, 3, tzinfo=timezone.utc).timestamp()
        with patch('app.webapp_tasks.time.time', return_value=now):
            sid = await self.jobs.run(tid)
        with patch('app.webapp_tasks.time.time', return_value=now):  # same module as app.main.time
            self.report(sid, retryable=True, retry_reason='browser_busy')
        restored = WebAppTasks(self.cfg, self.mgr, 'claude')
        self.assertEqual(restored.list()['tasks'][0]['runs'][0]['task_status'], 'blocked')
        self.finish(sid)
        with patch('app.webapp_tasks.time.time', return_value=now):
            await self.jobs.tick()
        self.assertEqual(self.jobs.get(tid)['retry']['attempt'], 1)
        # The occurrence outcome is frozen once checked: later chat turns cannot rewrite it.
        from app.browser import BrowserError
        with self.assertRaises(BrowserError):
            self.report(sid, outcome='completed', summary='Later chat')
        self.mgr.workers.clear()
        with patch('app.webapp_tasks.time.time', return_value=now + 300):
            await self.jobs.tick()
        self.assertEqual(self.mgr.send.await_count, 2)
        self.assertIn('[Automatic recovery]', self.mgr.send.call_args.args[1])

    def test_report_result_rejects_non_job_sessions(self):
        from app.browser import BrowserError
        self.create()
        with self.assertRaises(BrowserError):
            self.report('plain-chat')


if __name__ == "__main__":
    unittest.main()


class ApiJobTests(unittest.IsolatedAsyncioTestCase):
    """Задание API-провайдера — обычный общий чат: модель провайдера и хранение в data/conversations."""

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.projects, self.data = root / "Projects", root / "data"
        self.projects.mkdir()
        self.data.mkdir()
        self.cwd = self.projects / "alpha"
        self.cwd.mkdir()
        self.cfg = SimpleNamespace(data_dir=self.data, project_roots=(str(self.projects),),
                                   model=None, permission_mode="default")
        self.cfg.path_allowed = lambda path: Config.path_allowed(self.cfg, path)
        self.mgr = Manager(self.cfg)
        with patch("app.providers.fetch_models", return_value=[
                {"value": "vendor/one", "displayName": "One"},
                {"value": "vendor/two", "displayName": "Two"}]):
            self.account = await self.mgr.accounts.create_api("OpenRouter", "https://openrouter.ai/api/v1", "token-1")
        self.jobs = WebAppTasks(self.cfg, self.mgr, "api")

    def create(self, **patch):
        return self.jobs.create({"name": "API сводка", "cwd": str(self.cwd), "prompt": "Проверь логи",
                                 "schedule": {"kind": "daily", "time": "09:00"},
                                 "mode": "acceptEdits", "model": "vendor/two", **patch})

    async def test_api_job_creates_shared_chat_with_provider_model(self):
        tid = self.create()
        with patch.object(self.mgr, "send", new=AsyncMock()) as send:
            sid = await self.jobs.run(tid)
        chat = self.mgr.conversations.get(sid)
        self.assertIsNotNone(chat, "запуск API-задания хранится как общий чат")
        self.assertEqual((chat.engine, chat.data["title"]), ("api", "API сводка"))
        self.assertEqual(chat.data["folder"], str(self.cwd))
        self.assertEqual(chat.data["accounts"]["api"], self.account.id)
        child = chat.data["agents"]["api"]["sid"]
        self.assertEqual(self.mgr.api.get(child)["cwd"], str(self.cwd))
        self.assertEqual(self.mgr.prefs.get(child)["mode"], "acceptEdits")
        self.assertEqual(self.mgr.prefs.get(child)["model"], "vendor/two")
        self.assertEqual((self.data / "conversations" / f"{sid}.json").exists(), True)
        self.assertEqual((self.data / "api_sessions" / f"{child}.json").exists(), True)
        self.assertEqual((self.data / "api-jobs.json").exists(), True)
        send.assert_awaited_once()
        args = send.call_args.args
        self.assertEqual(args[0], sid)
        self.assertNotIn("report_result", args[1], "у API-агента нет браузерных инструментов задания")
        links = self.jobs.run_links()
        self.assertEqual(links[sid], {"id": tid, "engine": "api", "name": "API сводка"})

    async def test_api_job_uses_selected_account_and_tracks_worker_status(self):
        with patch("app.providers.fetch_models", return_value=[{"value": "vendor/one"}]):
            second = await self.mgr.accounts.create_api("Tooken Club", "https://tooken.test/v1", "token-2")
        tid = self.create(account=second.id, model="vendor/one", enabled=False)
        with patch.object(self.mgr, "send", new=AsyncMock()):
            sid = await self.jobs.run(tid)
        chat = self.mgr.conversations.get(sid)
        self.assertEqual(chat.data["accounts"]["api"], second.id)
        child = chat.data["agents"]["api"]["sid"]
        # Воркер API живёт на дочерней сессии провайдера, а не на публичном sid чата.
        self.mgr.workers[child] = SimpleNamespace(busy=True, queue=asyncio.Queue(), items=[])
        self.assertEqual(self.jobs.list()["tasks"][0]["runs"][0]["status"], "running")
        self.mgr.workers[child].busy = False
        self.mgr.workers[child].items = [{"kind": "result", "is_error": False}]
        await self.jobs.tick()
        self.assertEqual(self.jobs.list()["tasks"][0]["runs"][0]["status"], "ok")
        self.mgr.workers.clear()  # воркер закрылся после простоя
        self.assertEqual(self.jobs.list()["tasks"][0]["runs"][0]["status"], "ok")
