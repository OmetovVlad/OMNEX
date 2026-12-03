"""Offline regressions for the git tool panel: real temporary repositories, no network."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import gitops
from app.config import Config


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                          creationflags=gitops.NO_WINDOW).stdout.decode('utf-8', 'replace')


class GitOpsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='webapp-git-')
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.allowed = base / 'allowed'
        self.allowed.mkdir()
        self.cfg = SimpleNamespace(project_roots=(str(self.allowed),), data_dir=base / 'data')
        self.cfg.path_allowed = lambda path: Config.path_allowed(self.cfg, path)
        self.remote = base / 'remote.git'
        git(base, 'init', '-q', '--bare', '-b', 'main', str(self.remote))
        self.repo = self.allowed / 'проект'
        git(self.allowed, 'init', '-q', '-b', 'main', str(self.repo))
        for key, value in (('user.name', 'Тест'), ('user.email', 't@example.com'), ('core.autocrlf', 'false')):
            git(self.repo, 'config', key, value)
        self.write('файл.txt', 'привет\n')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-qm', 'Первый коммит')
        git(self.repo, 'remote', 'add', 'origin', str(self.remote))
        self.path = str(self.repo)

    def write(self, name, text):
        target = self.repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8', newline='\n')

    def assert_status(self, code, callback, *args, **kwargs):
        with self.assertRaises(HTTPException) as raised:
            callback(*args, **kwargs)
        self.assertEqual(raised.exception.status_code, code, raised.exception.detail)
        return raised.exception.detail

    def test_status_reports_branch_files_and_subfolder_resolves_to_root(self):
        self.write('файл.txt', 'привет\nмир\n')
        self.write('новый.txt', 'new\n')
        self.write('папка/вложенный.txt', 'x\n')
        (self.repo / 'папка').mkdir(exist_ok=True)
        status = gitops.status(self.cfg, str(self.repo / 'папка'))
        self.assertEqual(Path(status['root']), self.repo)
        self.assertEqual(status['branch'], 'main')
        self.assertEqual(status['remotes'], ['origin'])
        files = {f['path']: f for f in status['files']}
        self.assertTrue(files['файл.txt']['unstaged'])
        self.assertFalse(files['файл.txt']['staged'])
        self.assertTrue(files['новый.txt']['untracked'])
        self.assertIn('папка/', files)

    def test_not_a_repo_and_outside_roots(self):
        plain = self.allowed / 'plain'
        plain.mkdir()
        self.assert_status(404, gitops.status, self.cfg, str(plain))
        self.assert_status(403, gitops.status, self.cfg, str(self.remote))

    def test_stage_unstage_and_commit_with_unicode_message(self):
        self.write('файл.txt', 'привет\nмир\n')
        self.write('a b.txt', 'space\n')
        status = gitops.stage(self.cfg, self.path, ['файл.txt'], True)['status']
        self.assertTrue(next(f for f in status['files'] if f['path'] == 'файл.txt')['staged'])
        status = gitops.stage(self.cfg, self.path, ['файл.txt'], False)['status']
        self.assertFalse(next(f for f in status['files'] if f['path'] == 'файл.txt')['staged'])
        self.assert_status(409, gitops.commit, self.cfg, self.path, 'Ничего не подготовлено')
        result = gitops.commit(self.cfg, self.path, 'Исправление: «кириллица»\n\nПодробности', all_changes=True)
        self.assertEqual(result['status']['files'], [])
        commits = gitops.log(self.cfg, self.path)['commits']
        self.assertEqual(commits[0]['subject'], 'Исправление: «кириллица»')
        self.assertEqual(commits[0]['short'], result['commit'])
        detail = gitops.show(self.cfg, self.path, commits[0]['hash'])
        self.assertIn('Подробности', detail['message'])
        self.assertIn('+мир', detail['patch'])
        self.assertIn('a b.txt', detail['patch'])

    def test_diff_tracked_untracked_and_rejects_escape(self):
        self.write('файл.txt', 'привет\nмир\n')
        self.write('новый.txt', 'строка\n')
        self.assertIn('+мир', gitops.diff(self.cfg, self.path, 'файл.txt')['patch'])
        self.assertIn('+строка', gitops.diff(self.cfg, self.path, 'новый.txt', untracked=True)['patch'])
        self.assertTrue(gitops.diff(self.cfg, self.path, 'папка/', untracked=True)['directory'])
        self.assert_status(400, gitops.diff, self.cfg, self.path, '../outside.txt')
        self.assert_status(400, gitops.diff, self.cfg, self.path, 'C:/Windows/win.ini')

    def test_diff_in_repository_without_commits(self):
        empty = self.allowed / 'empty'
        git(self.allowed, 'init', '-q', '-b', 'main', str(empty))
        (empty / 'a.txt').write_text('a\n', encoding='utf-8')
        git(empty, 'add', 'a.txt')
        self.assertEqual(gitops.log(self.cfg, str(empty))['commits'], [])
        self.assertIn('+a', gitops.diff(self.cfg, str(empty), 'a.txt')['patch'])
        status = gitops.stage(self.cfg, str(empty), [], False)['status']
        self.assertTrue(status['files'][0]['untracked'])

    def test_branches_create_switch_delete(self):
        status = gitops.checkout(self.cfg, self.path, 'feature/новая', create=True)['status']
        self.assertEqual(status['branch'], 'feature/новая')
        self.write('f.txt', 'f\n')
        gitops.commit(self.cfg, self.path, 'feature', all_changes=True)
        gitops.checkout(self.cfg, self.path, 'main')
        data = gitops.branches(self.cfg, self.path)
        self.assertEqual(data['current'], 'main')
        self.assertEqual({b['name'] for b in data['local']}, {'main', 'feature/новая'})
        detail = self.assert_status(409, gitops.delete_branch, self.cfg, self.path, 'feature/новая')
        self.assertIn('принудительно', detail)
        gitops.delete_branch(self.cfg, self.path, 'feature/новая', force=True)
        self.assertEqual([b['name'] for b in gitops.branches(self.cfg, self.path)['local']], ['main'])

    def test_rejects_option_like_and_invalid_names(self):
        for name in ('-f', '--orphan=x', 'a..b', 'bad name', ''):
            with self.subTest(name=name):
                self.assert_status(400, gitops.checkout, self.cfg, self.path, name, create=True)
        self.assert_status(400, gitops.checkout, self.cfg, self.path, 'x', create=True, start='--all')
        self.assert_status(400, gitops.log, self.cfg, self.path, '--all')
        self.assert_status(404, gitops.show, self.cfg, self.path, '--stat')

    def test_switch_with_conflicting_changes_can_stash(self):
        gitops.checkout(self.cfg, self.path, 'other', create=True)
        self.write('файл.txt', 'другая ветка\n')
        gitops.commit(self.cfg, self.path, 'other', all_changes=True)
        gitops.checkout(self.cfg, self.path, 'main')
        self.write('файл.txt', 'локальная правка\n')
        detail = self.assert_status(409, gitops.checkout, self.cfg, self.path, 'other')
        self.assertIn('stash', detail)
        result = gitops.checkout(self.cfg, self.path, 'other', stash=True)
        self.assertTrue(result['stashed'])
        self.assertEqual(result['status']['branch'], 'other')
        self.assertEqual(len(result['status']['stashes']), 1)
        gitops.checkout(self.cfg, self.path, 'main')
        status = gitops.stash(self.cfg, self.path, 'pop', 0)['status']
        self.assertEqual(status['stashes'], [])
        self.assertEqual((self.repo / 'файл.txt').read_text(encoding='utf-8'), 'локальная правка\n')

    def test_stash_pop_keeps_staged_files_staged(self):
        self.write('файл.txt', 'подготовлено\n')
        gitops.stage(self.cfg, self.path, ['файл.txt'], True)
        self.write('новый.txt', 'n\n')
        status = gitops.stash(self.cfg, self.path, 'push')['status']
        self.assertEqual((status['files'], len(status['stashes'])), ([], 1))
        status = gitops.stash(self.cfg, self.path, 'pop', 0)['status']
        files = {f['path']: f for f in status['files']}
        self.assertTrue(files['файл.txt']['staged'])
        self.assertTrue(files['новый.txt']['untracked'])
        self.assert_status(409, gitops.stash, self.cfg, self.path, 'pop', 0)

    def test_push_sets_upstream_fetch_pull_and_remote_branch_checkout(self):
        status = gitops.sync(self.cfg, self.path, 'push')['status']
        self.assertEqual(status['upstream'], 'origin/main')
        clone = self.allowed / 'clone'
        git(self.allowed, 'clone', '-q', str(self.remote), str(clone))
        git(clone, 'config', 'user.name', 'B')
        git(clone, 'config', 'user.email', 'b@example.com')
        git(clone, 'switch', '-qc', 'remote-feature')
        (clone / 'r.txt').write_text('r\n', encoding='utf-8')
        git(clone, 'add', '-A')
        git(clone, 'commit', '-qm', 'remote')
        git(clone, 'push', '-q', 'origin', 'remote-feature', 'remote-feature:main')

        self.assertEqual(gitops.sync(self.cfg, self.path, 'fetch')['status']['behind'], 1)
        remote = gitops.branches(self.cfg, self.path)['remote']
        feature = next(b for b in remote if b['name'] == 'origin/remote-feature')
        self.assertEqual((feature['remote'], feature['short'], feature['local']), ('origin', 'remote-feature', None))
        self.assertEqual(gitops.sync(self.cfg, self.path, 'pull')['status']['behind'], 0)
        status = gitops.checkout(self.cfg, self.path, 'remote-feature', track='origin/remote-feature')['status']
        self.assertEqual((status['branch'], status['upstream']), ('remote-feature', 'origin/remote-feature'))

        self.write('local.txt', 'l\n')
        gitops.commit(self.cfg, self.path, 'local', all_changes=True)
        commits = gitops.log(self.cfg, self.path)['commits']
        self.assertTrue(commits[0]['unpushed'])
        self.assertFalse(commits[1]['unpushed'])

    def test_repos_lists_projects_and_nested_paths(self):
        found = gitops.repos(self.cfg, [str(self.repo / 'deep' / 'missing')])
        self.assertEqual([(Path(r['root']), r['branch']) for r in found], [(self.repo, 'main')])


if __name__ == '__main__':
    unittest.main()
