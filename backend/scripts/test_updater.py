"""Обновление из GitHub на настоящих временных репозиториях: «GitHub» — локальный bare-репозиторий, без сети."""
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import updater
from app.services.updater import UpdateError, Updater, github_slug


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True,
                          creationflags=updater.NO_WINDOW).stdout.strip()


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='omnex-update-')
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.remote = base / 'github.git'
        git(base, 'init', '-q', '--bare', '-b', 'main', str(self.remote))
        # Репозиторий разработчика: из него «выпускаются» обновления.
        self.dev = base / 'dev'
        git(base, 'init', '-q', '-b', 'main', str(self.dev))
        for key, value in (('user.name', 'Dev'), ('user.email', 'dev@example.com'), ('core.autocrlf', 'false')):
            git(self.dev, 'config', key, value)
        self.commit({'backend/app/x.py': 'A = 1\n', 'backend/requirements.txt': 'fastapi\n',
                     'frontend/src/a.ts': 'export {}\n', 'README.md': '# OMNEX\n'}, 'Первая версия')
        git(self.dev, 'remote', 'add', 'origin', str(self.remote))
        git(self.dev, 'push', '-q', 'origin', 'main')
        # Установка пользователя — клон «GitHub», уже с собранным интерфейсом.
        self.app = base / 'app'
        git(base, 'clone', '-q', str(self.remote), str(self.app))
        git(self.app, 'config', 'core.autocrlf', 'false')
        (self.app / 'frontend' / 'dist').mkdir(parents=True)
        (self.app / 'frontend' / 'dist' / 'index.html').write_text('old', 'utf-8')
        self.built = []
        self.up = self.make(self.app)

    def make(self, root):
        up = Updater(publish=lambda msg: None, busy=lambda: False, root=root)
        up._loop = mock.Mock()  # шаги сообщаются в цикл событий; в синхронных тестах — заглушка
        up._build_frontend = lambda changed: self.built.append(changed)
        return up

    def commit(self, files, message):
        for name, text in files.items():
            path = self.dev / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, 'utf-8')
        git(self.dev, 'add', '-A')
        git(self.dev, 'commit', '-qm', message)

    def release(self, files, message):
        self.commit(files, message)
        git(self.dev, 'push', '-q', 'origin', 'main')
        return git(self.dev, 'rev-parse', 'HEAD')

    def test_up_to_date(self):
        latest = self.up._check_sync()
        self.assertEqual(latest['behind'], 0)
        self.up.latest = latest
        self.assertFalse(self.up.available())
        self.assertFalse(self.up._apply_sync())

    def test_check_does_not_touch_fetch_head(self):
        # В папках iCloud/Dropbox старый FETCH_HEAD может быть выгружен облаком — проверка его не трогает.
        head = self.release({'backend/app/x.py': 'A = 2\n'}, 'Новая функция')
        (self.app / '.git' / 'FETCH_HEAD').unlink(missing_ok=True)
        self.assertEqual(self.up._check_sync()['sha'], head)
        self.assertFalse((self.app / '.git' / 'FETCH_HEAD').exists())

    def test_cloud_folder_error_is_retried_then_explained(self):
        real = self.up.git
        failures = []

        def flaky(*args, **kwargs):
            if args[0] == 'fetch' and len(failures) < 2:
                failures.append(args)
                raise UpdateError("error: cannot open '.git/FETCH_HEAD': Resource deadlock avoided")
            return real(*args, **kwargs)

        with mock.patch.object(self.up, 'git', side_effect=flaky), mock.patch.object(updater.time, 'sleep'):
            self.assertEqual(self.up._check_sync()['behind'], 0)  # третья попытка прошла
        self.assertEqual(len(failures), 2)

        def broken(*args, **kwargs):
            if args[0] == 'fetch':
                raise UpdateError("error: cannot open '.git/FETCH_HEAD': Resource deadlock avoided")
            return real(*args, **kwargs)

        with mock.patch.object(self.up, 'git', side_effect=broken), mock.patch.object(updater.time, 'sleep'):
            state = asyncio.run(self.up.check(force=True))
        self.assertIn('iCloud Drive', state['error'])
        self.assertIn('Resource deadlock avoided', state['error'])

    def test_old_git_without_no_write_fetch_head(self):
        real = self.up.git

        def old_git(*args, **kwargs):
            if '--no-write-fetch-head' in args:
                raise UpdateError("error: unknown option `no-write-fetch-head'")
            return real(*args, **kwargs)

        head = self.release({'backend/app/x.py': 'A = 3\n'}, 'Ещё')
        with mock.patch.object(self.up, 'git', side_effect=old_git):
            self.assertEqual(self.up._check_sync()['sha'], head)

    def test_backend_update_restarts_and_lists_commits(self):
        head = self.release({'backend/app/x.py': 'A = 2\n'}, 'Новая функция')
        self.up.latest = latest = self.up._check_sync()
        self.assertEqual((latest['behind'], latest['ahead']), (1, 0))
        self.assertEqual(latest['commits'][0]['title'], 'Новая функция')
        self.assertTrue(self.up.available())
        self.assertTrue(self.up._apply_sync())
        self.assertEqual(git(self.app, 'rev-parse', 'HEAD'), head)
        self.assertEqual(self.built, [])  # интерфейс не менялся — не пересобираем
        self.assertFalse(self.up.pending.exists())

    def test_frontend_only_update_does_not_restart(self):
        self.release({'frontend/src/a.ts': 'export const a = 1\n'}, 'Правка интерфейса')
        self.assertFalse(self.up._apply_sync())
        self.assertEqual(self.built, [['frontend/src/a.ts']])

    def test_running_revision_changes_only_after_restart(self):
        old = git(self.app, 'rev-parse', 'HEAD')
        head = self.release({'backend/app/x.py': 'A = 2\n'}, 'Правка сервера')
        statuses = []
        self.up.publish = statuses.append

        async def run():
            await self.up.apply()
            await self.up._task

        with mock.patch.object(updater, 'restart_process') as restart, mock.patch.object(updater.asyncio, 'sleep'):
            asyncio.run(run())
        restart.assert_called_once_with()
        self.assertEqual(statuses[-1]['state'], 'restarting')
        self.assertTrue(all(status['current']['sha'] == old for status in statuses))
        self.assertEqual(self.make(self.app).public()['current']['sha'], head)

    def test_requirements_change_installs_on_next_start(self):
        self.release({'backend/requirements.txt': 'fastapi\npsutil\n'}, 'Новая зависимость')
        self.assertTrue(self.up._apply_sync())
        self.assertTrue(self.up.pending.exists())

    def test_failed_build_rolls_back(self):
        old = git(self.app, 'rev-parse', 'HEAD')
        self.release({'frontend/src/a.ts': 'broken\n', 'backend/requirements.txt': 'x\n'}, 'Сломанная сборка')

        def fail(changed):
            raise UpdateError('сборка упала')
        self.up._build_frontend = fail
        with self.assertRaises(UpdateError):
            self.up._apply_sync()
        self.assertEqual(git(self.app, 'rev-parse', 'HEAD'), old)
        self.assertEqual(git(self.app, 'status', '--porcelain', '--untracked-files=no'), '')
        self.assertFalse(self.up.pending.exists())

    def test_refuses_local_changes(self):
        self.release({'backend/app/x.py': 'A = 3\n'}, 'Обновление')
        (self.app / 'backend' / 'notes.txt').write_text('мой файл', 'utf-8')  # неотслеживаемые файлы не мешают
        (self.app / 'README.md').write_text('правка пользователя\n', 'utf-8')
        with self.assertRaisesRegex(UpdateError, 'README.md'):
            self.up._apply_sync()
        git(self.app, 'checkout', '--', 'README.md')
        self.assertTrue(self.up._apply_sync())
        self.assertTrue((self.app / 'backend' / 'notes.txt').exists())

    def test_refuses_local_commits(self):
        self.release({'backend/app/x.py': 'A = 4\n'}, 'Обновление')
        for key, value in (('user.name', 'U'), ('user.email', 'u@example.com')):
            git(self.app, 'config', key, value)
        (self.app / 'mine.txt').write_text('1', 'utf-8')
        git(self.app, 'add', '-A')
        git(self.app, 'commit', '-qm', 'своё')
        self.up.latest = self.up._check_sync()
        self.assertEqual(self.up.latest['ahead'], 1)
        with self.assertRaisesRegex(UpdateError, 'git pull'):
            self.up._apply_sync()

    def test_refuses_other_branch(self):
        git(self.app, 'checkout', '-qb', 'feature')
        self.release({'backend/app/x.py': 'A = 7\n'}, 'Обновление')
        self.up.latest = self.up._check_sync()
        self.assertFalse(self.up.available())  # в своей ветке обновление не предлагаем
        with self.assertRaisesRegex(UpdateError, 'feature'):
            self.up._apply_sync()

    def test_configured_remote_overrides_origin(self):
        alternate = Path(self.temp.name) / 'other.git'
        git(self.dev, 'clone', '-q', '--bare', str(self.dev), str(alternate))
        head = self.release({'backend/app/x.py': 'A = 8\n'}, 'Другая копия')
        git(self.app, 'remote', 'set-url', 'origin', str(alternate))
        with mock.patch.dict(os.environ, {'UPDATE_REMOTE': str(self.remote)}):
            self.assertEqual(self.up._check_sync()['sha'], head)
            self.assertTrue(self.up._apply_sync())
        self.assertEqual(git(self.app, 'rev-parse', 'HEAD'), head)

    def test_zip_install_becomes_git_clone_and_keeps_settings(self):
        head = self.release({'backend/app/x.py': 'A = 5\n'}, 'Свежая версия')
        zipped = Path(self.temp.name) / 'zip'
        shutil.copytree(self.app, zipped, ignore=shutil.ignore_patterns('.git'))
        (zipped / 'backend' / '.env').write_text('SECRET=1\n', 'utf-8')
        (zipped / 'backend' / 'data').mkdir()
        (zipped / 'backend' / 'data' / 'chat.json').write_text('{}', 'utf-8')
        up = self.make(zipped)
        self.assertFalse(up.is_git())
        with mock.patch.dict(os.environ, {'UPDATE_REMOTE': str(self.remote)}):
            self.assertTrue(up._apply_sync())
        self.assertEqual(git(zipped, 'rev-parse', 'HEAD'), head)
        self.assertEqual(git(zipped, 'rev-parse', '--abbrev-ref', 'HEAD'), 'main')
        self.assertEqual((zipped / 'backend' / 'app' / 'x.py').read_text('utf-8'), 'A = 5\n')
        self.assertEqual((zipped / 'backend' / '.env').read_text('utf-8'), 'SECRET=1\n')
        self.assertTrue((zipped / 'backend' / 'data' / 'chat.json').exists())
        self.assertTrue(up.pending.exists())  # зависимости архива неизвестны — переустанавливаем
        # Следующее обновление — уже обычное, через git.
        self.release({'backend/app/x.py': 'A = 6\n'}, 'Ещё одна')
        up._current = None
        self.assertEqual(up._check_sync()['behind'], 1)

    def test_apply_refused_while_agents_work(self):
        up = Updater(publish=lambda msg: None, busy=lambda: True, root=self.app)
        with self.assertRaisesRegex(UpdateError, 'агенты'):
            asyncio.run(up.apply())

    def test_status_is_cached(self):
        status = self.up.public()
        self.assertEqual(status['current']['sha'], git(self.app, 'rev-parse', 'HEAD'))
        with mock.patch.object(self.up, 'git', side_effect=AssertionError('git на каждый статус')):
            self.up.public()

    def test_github_slug(self):
        self.assertEqual(github_slug('https://github.com/OmetovVlad/OMNEX.git'), 'OmetovVlad/OMNEX')
        self.assertEqual(github_slug('git@github.com:someone/omnex-fork.git'), 'someone/omnex-fork')
        self.assertEqual(github_slug('https://github.com/a/b/'), 'a/b')
        self.assertIsNone(github_slug('https://gitlab.com/a/b.git'))


if __name__ == '__main__':
    unittest.main()
