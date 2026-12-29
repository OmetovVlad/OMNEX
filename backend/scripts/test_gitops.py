"""Offline regressions for the git tool panel: real temporary repositories, no network."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace



sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import git as gitops
from app.integrations.git import NO_WINDOW
from app.config import Config
from app.core.exceptions import AppError
from app.api.exception_handlers import STATUS_CODES


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                          creationflags=NO_WINDOW).stdout.decode('utf-8', 'replace')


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
        with self.assertRaises(AppError) as raised:
            callback(*args, **kwargs)
        self.assertEqual(STATUS_CODES[type(raised.exception)], code, str(raised.exception))
        return str(raised.exception)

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

    # ---------- полноценный клиент ----------

    def act(self, action, /, **args):
        return gitops.action(self.cfg, self.path, action, args)

    def commit_file(self, name, text, message):
        self.write(name, text)
        gitops.commit(self.cfg, self.path, message, all_changes=True)

    def test_graph_log_over_all_branches_and_search(self):
        self.act('branch.create', name='feature', checkout=True)
        self.commit_file('f.txt', 'f\n', 'Фича: поиск')
        self.act('branch.create', name='side', start='main')
        gitops.checkout(self.cfg, self.path, 'main')
        self.commit_file('m.txt', 'm\n', 'Основная ветка')
        current = gitops.log(self.cfg, self.path)['commits']
        self.assertEqual([c['subject'] for c in current], ['Основная ветка', 'Первый коммит'])
        graph = gitops.log(self.cfg, self.path, all_refs=True, limit=100)['commits']
        self.assertEqual({c['subject'] for c in graph}, {'Основная ветка', 'Фича: поиск', 'Первый коммит'})
        self.assertTrue(all(c['parents'] or c['subject'] == 'Первый коммит' for c in graph))
        found = gitops.log(self.cfg, self.path, all_refs=True, search='фича', mode='message')['commits']
        self.assertEqual([c['subject'] for c in found], ['Фича: поиск'])
        self.assertEqual(len(gitops.log(self.cfg, self.path, all_refs=True, search='тест', mode='author')['commits']), 3)
        by_hash = gitops.log(self.cfg, self.path, search=graph[-1]['short'], mode='hash')['commits']
        self.assertEqual(by_hash[0]['hash'], graph[-1]['hash'])
        by_file = gitops.log(self.cfg, self.path, all_refs=True, file='f.txt')['commits']
        self.assertEqual([c['subject'] for c in by_file], ['Фича: поиск'])
        self.assert_status(400, gitops.log, self.cfg, self.path, search='x', mode='--all')

    def test_commit_info_lists_files_and_diffs_one_file(self):
        self.write('файл.txt', 'привет\nмир\n')
        self.write('новый.txt', 'n\n')
        git(self.repo, 'mv', 'файл.txt', 'переименован.txt')
        self.write('переименован.txt', 'привет\nмир\n')
        gitops.commit(self.cfg, self.path, 'Изменения', all_changes=True)
        head = gitops.log(self.cfg, self.path)['commits'][0]['hash']
        info = gitops.commit_info(self.cfg, self.path, head)
        files = {f['path']: f for f in info['files']}
        self.assertEqual(files['новый.txt']['status'], 'A')
        self.assertEqual(files['переименован.txt']['orig'], 'файл.txt')
        self.assertEqual(files['переименован.txt']['added'], 1)
        self.assertIn('main', info['branches'])
        patch = gitops.commit_diff(self.cfg, self.path, head, 'переименован.txt', 'файл.txt')['patch']
        self.assertIn('rename to переименован.txt', patch)
        self.assertIn('+мир', patch)
        self.assertNotIn('новый.txt', patch)
        self.assert_status(404, gitops.commit_info, self.cfg, self.path, '--all')

    def test_stash_entry_shows_untracked_files(self):
        self.write('файл.txt', 'stash\n')
        self.write('новый.txt', 'новый\n')
        self.act('stash.save', message='проба')
        info = gitops.commit_info(self.cfg, self.path, 'stash@{0}')
        files = {f['path']: f for f in info['files']}
        self.assertEqual(files['файл.txt']['status'], 'M')
        self.assertTrue(files['новый.txt']['untracked'])
        patch = gitops.commit_diff(self.cfg, self.path, 'stash@{0}', 'новый.txt', untracked=True)['patch']
        self.assertIn('+новый', patch)

    def test_partial_staging_with_patch_and_separate_diffs(self):
        lines = [f'строка {i}' for i in range(1, 13)]
        self.commit_file('код.txt', '\n'.join(lines) + '\n', 'База')
        lines[0], lines[11] = 'A', 'C'
        self.write('код.txt', '\n'.join(lines) + '\n')
        unstaged = gitops.diff(self.cfg, self.path, 'код.txt', mode='unstaged')['patch']
        header, _, body = unstaged.partition('@@')
        first_hunk = '@@' + body.split('\n@@')[0]
        self.act('apply', patch=header + first_hunk + '\n', cached=True)
        staged = gitops.diff(self.cfg, self.path, 'код.txt', mode='staged')['patch']
        self.assertIn('+A', staged)
        self.assertNotIn('+C', staged)
        self.assertIn('+C', gitops.diff(self.cfg, self.path, 'код.txt', mode='unstaged')['patch'])
        # убрать обратно из индекса
        self.act('apply', patch=staged, cached=True, reverse=True)
        self.assertEqual(gitops.diff(self.cfg, self.path, 'код.txt', mode='staged')['patch'], '')
        self.assert_status(400, self.act, 'apply', patch='rm -rf /')

    def test_discard_unstaged_staged_and_untracked(self):
        self.write('файл.txt', 'правка\n')
        self.write('мусор/x.txt', 'x\n')
        self.write('добавлен.txt', 'a\n')
        git(self.repo, 'add', 'добавлен.txt')
        self.act('discard', files=['файл.txt', 'мусор/'])
        self.assertEqual((self.repo / 'файл.txt').read_text(encoding='utf-8'), 'привет\n')
        self.assertFalse((self.repo / 'мусор').exists())
        self.act('discard', files=['добавлен.txt'], staged=True)
        self.assertFalse((self.repo / 'добавлен.txt').exists())
        self.assertEqual(gitops.status(self.cfg, self.path)['files'], [])

    def test_merge_conflict_resolve_and_continue(self):
        self.act('branch.create', name='other', checkout=True)
        self.commit_file('файл.txt', 'их\n', 'Их правка')
        gitops.checkout(self.cfg, self.path, 'main')
        self.commit_file('файл.txt', 'наша\n', 'Наша правка')
        result = self.act('merge', ref='other', mode='no-ff')
        self.assertTrue(result['conflict'])
        self.assertEqual(result['status']['operation'], 'merge')
        self.assert_status(400, self.act, 'op.skip')
        status = self.act('resolve', files=['файл.txt'], side='theirs')['status']
        self.assertFalse(any(f['conflict'] for f in status['files']))
        status = self.act('op.continue')['status']
        self.assertIsNone(status['operation'])
        self.assertEqual((self.repo / 'файл.txt').read_text(encoding='utf-8'), 'их\n')
        self.assertEqual(len(gitops.log(self.cfg, self.path)['commits'][0]['parents']), 2)

    def test_merge_abort_cherry_pick_revert_and_reset(self):
        self.act('branch.create', name='other', checkout=True)
        self.commit_file('a.txt', 'a\n', 'A')
        pick = gitops.log(self.cfg, self.path)['commits'][0]['hash']
        gitops.checkout(self.cfg, self.path, 'main')
        self.act('cherry-pick', commit=pick)
        self.assertEqual(gitops.log(self.cfg, self.path)['commits'][0]['subject'], 'A')
        head = gitops.log(self.cfg, self.path)['commits'][0]['hash']
        self.act('revert', commit=head)
        self.assertFalse((self.repo / 'a.txt').exists())
        first = gitops.log(self.cfg, self.path)['commits'][-1]['hash']
        status = self.act('reset', commit=first, mode='soft')['status']
        self.assertEqual(len(gitops.log(self.cfg, self.path)['commits']), 1)
        self.assertEqual(status['files'], [])  # A и его отмена взаимно погасились
        self.act('reset', commit=first, mode='hard')
        self.assert_status(400, self.act, 'reset', commit=first, mode='keep')
        # конфликтующий cherry-pick и отмена
        self.commit_file('a.txt', 'другое\n', 'Другое A')
        result = self.act('cherry-pick', commit=pick)
        self.assertTrue(result['conflict'])
        self.assertEqual(self.act('op.abort')['status']['operation'], None)

    def test_rebase_tags_rename_and_amend(self):
        self.act('branch.create', name='feature', checkout=True)
        self.commit_file('f.txt', 'f\n', 'Фича')
        gitops.checkout(self.cfg, self.path, 'main')
        self.commit_file('m.txt', 'm\n', 'Основа')
        gitops.checkout(self.cfg, self.path, 'feature')
        self.act('rebase', onto='main')
        subjects = [c['subject'] for c in gitops.log(self.cfg, self.path)['commits']]
        self.assertEqual(subjects, ['Фича', 'Основа', 'Первый коммит'])
        self.act('tag.create', name='v1.0', message='Релиз «один»')
        self.act('tag.create', name='лёгкий', commit=gitops.log(self.cfg, self.path)['commits'][1]['hash'])
        tags = {t['name']: t for t in gitops.branches(self.cfg, self.path)['tags']}
        self.assertTrue(tags['v1.0']['annotated'])
        self.assertEqual(tags['v1.0']['subject'], 'Релиз «один»')
        self.assertFalse(tags['лёгкий']['annotated'])
        self.act('tag.delete', name='лёгкий')
        self.assert_status(400, self.act, 'tag.create', name='-d')
        self.act('branch.rename', branch='feature', name='feature/новое-имя')
        self.assertEqual(gitops.status(self.cfg, self.path)['branch'], 'feature/новое-имя')
        self.assertEqual(gitops.head_message(self.cfg, self.path)['message'], 'Фича')
        gitops.commit(self.cfg, self.path, 'Фича (исправлено)', amend=True)
        self.assertEqual([c['subject'] for c in gitops.log(self.cfg, self.path)['commits']][:2], ['Фича (исправлено)', 'Основа'])

    def test_push_options_fast_forward_other_branch_and_remote_delete(self):
        self.act('push')
        self.act('branch.create', name='topic')
        self.act('push', branch='topic')
        self.assertEqual(gitops.branches(self.cfg, self.path)['remotes'][0]['name'], 'origin')
        clone = self.allowed / 'clone'
        git(self.allowed, 'clone', '-q', str(self.remote), str(clone))
        git(clone, 'config', 'user.name', 'B')
        git(clone, 'config', 'user.email', 'b@example.com')
        git(clone, 'switch', '-q', 'topic')
        (clone / 't.txt').write_text('t\n', encoding='utf-8')
        git(clone, 'add', '-A')
        git(clone, 'commit', '-qm', 'topic remote')
        git(clone, 'push', '-q')
        self.act('fetch')
        local = {b['name']: b for b in gitops.branches(self.cfg, self.path)['local']}
        self.assertEqual(local['topic']['behind'], 1)
        self.act('branch.ff', branch='topic')
        local = {b['name']: b for b in gitops.branches(self.cfg, self.path)['local']}
        self.assertEqual(local['topic']['behind'], 0)
        self.assert_status(409, self.act, 'branch.ff', branch='main')
        self.act('branch.delete_remote', ref='origin/topic')
        self.assertNotIn('origin/topic', {b['name'] for b in gitops.branches(self.cfg, self.path)['remote']})
        self.assert_status(400, self.act, 'branch.delete_remote', ref='--all')
        self.assert_status(400, self.act, 'nope')

    def test_ignore_appends_once(self):
        self.write('.gitignore', 'node_modules/')
        self.write('build.log', 'x\n')
        self.act('ignore', pattern='*.log')
        self.act('ignore', pattern='*.log')
        self.assertEqual((self.repo / '.gitignore').read_text(encoding='utf-8'), 'node_modules/\n*.log\n')
        self.assert_status(400, self.act, 'ignore', pattern='a\nb')

    # ---------- интерактивный rebase, blame, сравнение ----------

    def history(self):
        return [c['subject'] for c in gitops.log(self.cfg, self.path)['commits']]

    def test_interactive_rebase_reorders_squashes_rewords_and_drops(self):
        for name in ('A', 'B', 'C', 'D'):
            self.commit_file(f'{name}.txt', f'{name}\n', f'Коммит {name}')
        base = gitops.log(self.cfg, self.path)['commits'][-1]['hash']  # «Первый коммит»
        plan = gitops.rebase_plan(self.cfg, self.path, base)
        self.assertEqual([c['message'] for c in plan['commits']], ['Коммит A', 'Коммит B', 'Коммит C', 'Коммит D'])
        by = {c['message']: c['hash'] for c in plan['commits']}
        todo = [
            {'hash': by['Коммит C'], 'action': 'reword', 'message': 'C: «новое» имя\n\nс описанием'},
            {'hash': by['Коммит A'], 'action': 'pick'},
            {'hash': by['Коммит B'], 'action': 'fixup'},
            {'hash': by['Коммит D'], 'action': 'drop'},
        ]
        result = self.act('rebase.interactive', base=base, todo=todo)
        self.assertNotIn('conflict', result)
        self.assertIsNone(result['status']['operation'])
        self.assertEqual(self.history(), ['Коммит A', 'C: «новое» имя', 'Первый коммит'])
        self.assertTrue((self.repo / 'B.txt').exists())
        self.assertFalse((self.repo / 'D.txt').exists())
        self.assertIn('с описанием', git(self.repo, 'log', '-1', '--skip=1', '--format=%B'))
        self.assertFalse((self.repo / '.git' / 'webapp-rebase').exists())

    def test_interactive_rebase_squash_root_and_validation(self):
        self.commit_file('A.txt', 'A\n', 'Коммит A')
        plan = gitops.rebase_plan(self.cfg, self.path)  # от самого первого коммита (--root)
        hashes = [c['hash'] for c in plan['commits']]
        self.assertEqual(len(hashes), 2)
        bad = [{'hash': hashes[0], 'action': 'squash'}, {'hash': hashes[1], 'action': 'pick'}]
        self.assert_status(400, self.act, 'rebase.interactive', todo=bad)
        self.assert_status(400, self.act, 'rebase.interactive', todo=[{'hash': h, 'action': 'drop'} for h in hashes])
        self.assert_status(409, self.act, 'rebase.interactive', todo=[{'hash': hashes[0], 'action': 'pick'}])
        self.act('rebase.interactive', todo=[{'hash': hashes[0], 'action': 'pick'}, {'hash': hashes[1], 'action': 'squash'}])
        self.assertEqual(len(gitops.log(self.cfg, self.path)['commits']), 1)
        message = git(self.repo, 'log', '-1', '--format=%B')
        self.assertIn('Первый коммит', message)
        self.assertIn('Коммит A', message)
        self.assertNotIn('#', message)

    def test_interactive_rebase_conflict_continues_with_new_message(self):
        self.commit_file('файл.txt', 'один\n', 'Один')
        self.commit_file('файл.txt', 'два\n', 'Два')
        base = gitops.log(self.cfg, self.path)['commits'][-1]['hash']
        by = {c['message']: c['hash'] for c in gitops.rebase_plan(self.cfg, self.path, base)['commits']}
        # Переставляем: «Два» раньше «Один» — конфликт
        result = self.act('rebase.interactive', base=base, todo=[
            {'hash': by['Два'], 'action': 'reword', 'message': 'Два (переименован)'},
            {'hash': by['Один'], 'action': 'pick'},
        ])
        self.assertTrue(result['conflict'])
        self.assertEqual(result['status']['operation'], 'rebase')
        self.write('файл.txt', 'два\n')
        gitops.stage(self.cfg, self.path, ['файл.txt'], True)
        status = self.act('op.continue')['status']
        while status['operation']:
            self.write('файл.txt', 'один\n')
            gitops.stage(self.cfg, self.path, ['файл.txt'], True)
            status = self.act('op.continue')['status']
        self.assertIn('Два (переименован)', self.history())
        self.assert_status(409, gitops.rebase_plan, self.cfg, self.path, gitops.log(self.cfg, self.path)['commits'][0]['hash'])

    def test_rebase_plan_refuses_merges(self):
        self.act('branch.create', name='side', checkout=True)
        self.commit_file('s.txt', 's\n', 'side')
        gitops.checkout(self.cfg, self.path, 'main')
        self.commit_file('m.txt', 'm\n', 'main')
        self.act('merge', ref='side', mode='no-ff')
        first = gitops.log(self.cfg, self.path, limit=10)['commits'][-1]['hash']
        self.assertIn('слияния', self.assert_status(409, gitops.rebase_plan, self.cfg, self.path, first))

    def test_interactive_rebase_autostash_keeps_staged_changes(self):
        self.commit_file('A.txt', 'A\n', 'Коммит A')
        base = gitops.log(self.cfg, self.path)['commits'][-1]['hash']
        plan = gitops.rebase_plan(self.cfg, self.path, base)['commits']
        self.write('файл.txt', 'подготовлено\n')
        gitops.stage(self.cfg, self.path, ['файл.txt'], True)
        self.write('A.txt', 'не подготовлено\n')
        self.assert_status(409, self.act, 'rebase.interactive', base=base, todo=[{'hash': plan[0]['hash'], 'action': 'reword', 'message': 'A2'}])
        status = self.act('rebase.interactive', base=base, autostash=True,
                          todo=[{'hash': plan[0]['hash'], 'action': 'reword', 'message': 'A2'}])['status']
        files = {f['path']: f for f in status['files']}
        self.assertTrue(files['файл.txt']['staged'])
        self.assertFalse(files['A.txt']['staged'])
        self.assertEqual(status['stashes'], [])
        self.assertEqual(self.history()[0], 'A2')

    def test_worktrees_and_submodules(self):
        result = self.act('worktree.add', name='проект-фича', branch='фича', create=True)
        target = Path(result['path'])
        self.assertTrue((target / 'файл.txt').exists())
        trees = gitops.branches(self.cfg, self.path)['worktrees']
        self.assertEqual([(w['current'], w['branch']) for w in trees], [(True, 'main'), (False, 'фича')])
        self.assertTrue(trees[1]['allowed'])
        self.assert_status(409, self.act, 'worktree.add', name='проект-фича', branch='другая', create=True)
        self.assert_status(400, self.act, 'worktree.add', name='../вне', branch='x', create=True)
        self.assert_status(400, self.act, 'worktree.remove', path=self.path)
        self.act('worktree.remove', path=str(target))
        self.assertFalse(target.exists())
        self.assertEqual(len(gitops.branches(self.cfg, self.path)['worktrees']), 1)
        # подмодуль из локального репозитория
        lib = self.allowed / 'lib'
        git(self.allowed, 'init', '-q', '-b', 'main', str(lib))
        (lib / 'l.txt').write_text('l\n', encoding='utf-8')
        git(lib, '-c', 'user.name=L', '-c', 'user.email=l@e', 'add', '-A')
        git(lib, '-c', 'user.name=L', '-c', 'user.email=l@e', 'commit', '-qm', 'lib')
        git(self.repo, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(lib), 'vendor/lib')
        subs = gitops.branches(self.cfg, self.path)['submodules']
        self.assertEqual([(s['path'], s['state']) for s in subs], [('vendor/lib', 'ok')])

    def test_blame_and_compare(self):
        self.commit_file('файл.txt', 'привет\nмир\n', 'Вторая строка')
        self.write('файл.txt', 'привет\nмир\nещё\n')
        data = gitops.blame(self.cfg, self.path, 'файл.txt')
        subjects = [data['commits'][line['hash']]['summary'] for line in data['lines'][:2]]
        self.assertEqual(subjects, ['Первый коммит', 'Вторая строка'])
        self.assertTrue(data['commits'][data['lines'][2]['hash']]['uncommitted'])
        commits = gitops.log(self.cfg, self.path)['commits']
        old = gitops.blame(self.cfg, self.path, 'файл.txt', rev=commits[1]['hash'])
        self.assertEqual([line['text'] for line in old['lines']], ['привет'])
        cmp = gitops.compare(self.cfg, self.path, commits[1]['hash'], commits[0]['hash'])
        self.assertEqual((cmp['ahead'], cmp['behind'], cmp['files'][0]['path']), (1, 0, 'файл.txt'))
        patch = gitops.commit_diff(self.cfg, self.path, commits[0]['hash'], 'файл.txt', base=commits[1]['hash'])['patch']
        self.assertIn('+мир', patch)
        self.assert_status(400, gitops.blame, self.cfg, self.path, '../x')


if __name__ == '__main__':
    unittest.main()
