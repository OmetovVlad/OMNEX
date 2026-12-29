"""Offline regressions for bounded previews and filesystem access boundaries."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch



sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import filesystem as fs
from app.config import Config
from app.core.exceptions import AppError
from app.api.exception_handlers import STATUS_CODES


class FilesystemTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='webapp-explorer-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.allowed = self.root / 'allowed'
        self.allowed.mkdir()
        self.cfg = SimpleNamespace(project_roots=(str(self.allowed),), data_dir=self.root / 'data')
        self.cfg.path_allowed = lambda path: Config.path_allowed(self.cfg, path)

    def write(self, name, data):
        path = self.allowed / name
        path.write_bytes(data)
        return str(path)

    def test_unassigned_workspaces_are_allowed_without_opening_other_app_data(self):
        workspace = self.cfg.data_dir / 'workspaces' / 'chat'
        workspace.mkdir(parents=True)
        self.assertTrue(self.cfg.path_allowed(str(workspace)))
        self.assertFalse(self.cfg.path_allowed(str(self.cfg.data_dir / 'conversations')))
        self.assertFalse(self.cfg.path_allowed(str(workspace / '..' / '..' / 'secrets')))

    def assert_status(self, status, callback, *args):
        with self.assertRaises(AppError) as raised:
            callback(*args)
        self.assertEqual(STATUS_CODES[type(raised.exception)], status)

    def test_listing_hides_hidden_and_keeps_folders_first(self):
        (self.allowed / 'project').mkdir()
        self.write('readme.txt', b'hello')
        self.write('.env', b'local')
        listing = fs.listing(self.cfg, str(self.allowed))
        self.assertEqual([e['name'] for e in listing['entries']], ['project', 'readme.txt'])
        self.assertEqual(listing['hidden_count'], 1)
        # Родитель разрешённой папки доступен как путь к ней (см. test_ancestor_folders_*).
        self.assertEqual(listing['parent'], str(self.root.resolve()))
        self.assertEqual(len(fs.listing(self.cfg, str(self.allowed), True)['entries']), 3)

    def test_preview_encodings_and_html_are_plain_text(self):
        for name, text, encoding in [('utf8.txt', 'Привет мир', 'utf-8-sig'),
                                     ('utf16.txt', 'Привет мир', 'utf-16'),
                                     ('ansi.txt', 'Привет мир', 'cp1251'),
                                     ('page.html', '<script>alert(1)</script>', 'utf-8')]:
            with self.subTest(name=name):
                result = fs.preview(self.cfg, self.write(name, text.encode(encoding)))
                self.assertEqual(result['kind'], 'text')
                self.assertEqual(result['content'], text)

    def test_empty_binary_and_image(self):
        self.assertEqual(fs.preview(self.cfg, self.write('empty.txt', b''))['content'], '')
        self.assertEqual(fs.preview(self.cfg, self.write('binary.bin', b'MZ\x00\x02'))['kind'], 'unsupported')
        self.assertEqual(fs.preview(self.cfg, self.write('photo.png', b'png'))['kind'], 'image')

    def test_preview_is_bounded_without_breaking_unicode(self):
        value = ('Я' * fs.PREVIEW_LIMIT).encode()
        with patch.object(fs, 'PREVIEW_LIMIT', 101):
            result = fs.preview(self.cfg, self.write('large.txt', value))
        self.assertTrue(result['truncated'])
        self.assertEqual(result['content'], 'Я' * 50)
        self.assertEqual(result['encoding'], 'UTF-8')

    def test_large_image_not_loaded(self):
        with patch.object(fs, 'IMAGE_LIMIT', 5):
            self.assertEqual(fs.preview(self.cfg, self.write('large.png', b'123456'))['kind'], 'unsupported')

    def test_resolve_file_returns_parent_and_normalized_path(self):
        path = self.write('файл с пробелом.txt', b'hello')
        result = fs.resolve(self.cfg, path)
        self.assertFalse(result['dir'])
        self.assertEqual(result['path'], path)
        self.assertEqual(result['parent'], str(self.allowed))

    def test_denied_and_missing_paths(self):
        outside = self.root / 'outside.txt'
        outside.write_text('outside')
        self.assert_status(403, fs.preview, self.cfg, str(outside))
        sibling = self.root / 'sibling'
        sibling.mkdir()
        self.assert_status(403, fs.listing, self.cfg, str(sibling))
        self.assert_status(403, fs.resolve, self.cfg, str(self.allowed / '..' / 'outside.txt'))
        self.assert_status(404, fs.preview, self.cfg, str(self.allowed / 'missing.txt'))
        self.assert_status(400, fs.preview, self.cfg, str(self.allowed))

    def test_ancestor_folders_show_only_the_way_to_allowed_roots(self):
        # Как /home/user над /home/user/Projects и /home/user/Obsidian: видна только цепочка к разрешённым папкам.
        other = self.root / 'other'
        other.mkdir()
        (other / 'secret.txt').write_text('secret', 'utf-8')
        (self.root / 'note.txt').write_text('note', 'utf-8')
        parent = fs.listing(self.cfg, str(self.root))
        self.assertEqual([e['name'] for e in parent['entries']], [self.allowed.name])
        self.assertTrue(parent['entries'][0]['dir'])
        self.assertFalse(parent['allowed'])
        self.assertTrue(fs.listing(self.cfg, str(self.allowed))['allowed'])
        self.assertEqual(parent['parent'], str(self.root.resolve().parent))
        self.assertEqual(fs.resolve(self.cfg, str(self.root))['dir'], True)
        self.assert_status(403, fs.preview, self.cfg, str(other / 'secret.txt'))

    def test_full_access_opens_files_outside_project_roots(self):
        outside = self.root / 'outside.txt'
        outside.write_text('outside', 'utf-8')
        self.cfg.project_roots = ('*', str(self.allowed))
        self.assertEqual(fs.preview(self.cfg, str(outside))['content'], 'outside')
        self.assertEqual(fs.listing(self.cfg, str(self.allowed))['parent'], str(self.root.resolve()))

    def test_drive_shortcuts_respect_project_roots(self):
        with patch.object(fs, '_drive_paths', return_value=[self.root, self.allowed]):
            self.assertEqual([drive['path'] for drive in fs.roots(self.cfg)['drives']], [str(self.allowed)])

    @unittest.skipIf(os.name == 'nt', 'POSIX volumes')
    def test_linux_lists_removable_and_wsl_mounts_without_system_mounts(self):
        root = SimpleNamespace(device='/dev/sda', mountpoint='/', fstype='ext4')
        duplicate = SimpleNamespace(device='/dev/sda', mountpoint='/mnt/wslg/distro', fstype='ext4')
        removable = SimpleNamespace(device='/dev/sdb', mountpoint='/media/user/Backup', fstype='ext4')
        host_drive = SimpleNamespace(device='D:', mountpoint='/mnt/d', fstype='9p')
        drivers = SimpleNamespace(device='drivers', mountpoint='/usr/lib/wsl/drivers', fstype='9p')
        with patch.object(fs.sys, 'platform', 'linux'), patch.object(
            fs.psutil, 'disk_partitions', side_effect=[[root, duplicate, removable], [root, duplicate, removable, host_drive, drivers]]
        ):
            self.assertEqual(fs._drive_paths(), [Path('/'), Path('/media/user/Backup'), Path('/mnt/d')])

    @unittest.skipIf(os.name == 'nt', 'POSIX volumes')
    def test_macos_lists_external_volumes_separately_from_system_volumes(self):
        root = SimpleNamespace(device='/dev/disk1s1', mountpoint='/')
        data = SimpleNamespace(device='/dev/disk1s2', mountpoint='/System/Volumes/Data')
        removable = SimpleNamespace(device='/dev/disk2s1', mountpoint='/Volumes/Backup')
        with patch.object(fs.sys, 'platform', 'darwin'), patch.object(fs.psutil, 'disk_partitions', return_value=[root, data, removable]):
            self.assertEqual(fs._drive_paths(), [Path('/'), Path('/Volumes/Backup')])

    def test_environment_path_expansion(self):
        with patch.dict(os.environ, WEBAPP_EXPLORER_FIXTURE=str(self.allowed)):
            value = '%WEBAPP_EXPLORER_FIXTURE%' if os.name == 'nt' else '$WEBAPP_EXPLORER_FIXTURE'
            self.assertEqual(fs.resolve(self.cfg, value)['path'], str(self.allowed))

    def test_symlink_cannot_escape_root(self):
        target = self.root / 'private.txt'
        target.write_text('private')
        link = self.allowed / 'shortcut.txt'
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest('Creating symlinks is unavailable for this Windows account')
        self.assert_status(403, fs.preview, self.cfg, str(link))
        self.assertNotIn('shortcut.txt', [e['name'] for e in fs.listing(self.cfg, str(self.allowed))['entries']])

    def test_listing_reports_actual_limit(self):
        for i in range(3001):
            (self.allowed / f'{i:04}.txt').touch()
        result = fs.listing(self.cfg, str(self.allowed))
        self.assertEqual(len(result['entries']), 3000)
        self.assertEqual(result['total'], 3001)
        self.assertTrue(result['truncated'])


if __name__ == '__main__':
    unittest.main()
