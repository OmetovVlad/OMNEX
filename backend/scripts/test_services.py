"""Offline regressions for project services: real local HTTP servers, no network or docker daemon."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import local_services as services
from app.config import Config
from app.core.exceptions import AppError
from app.api.exception_handlers import STATUS_CODES

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class ServicesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='webapp-services-')
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.allowed = base / 'projects'
        self.project = self.allowed / 'сайт'
        self.project.mkdir(parents=True)
        (self.project / 'index.html').write_text('<title>Тестовый сайт</title>', encoding='utf-8')
        self.outside = base / 'outside'
        self.outside.mkdir()
        self.cfg = SimpleNamespace(project_roots=(str(self.allowed), '*'), data_dir=base / 'data')
        self.cfg.path_allowed = lambda path: Config.path_allowed(self.cfg, path)
        services._probe_cache.clear()

    def serve(self, cwd, *args, wrapper=False):
        port = free_port()
        command = [sys.executable, '-m', 'http.server', str(port), '--bind', '127.0.0.1', *args]
        if wrapper:  # родитель того же типа, как перезапускающий процесс uvicorn --reload
            command = [sys.executable, '-c', f'import subprocess; subprocess.call({command!r})']
        proc = subprocess.Popen(command, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        self.addCleanup(lambda: (self.kill(proc.pid), proc.wait(10)))
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                socket.create_connection(('127.0.0.1', port), timeout=0.5).close()
                return proc, port
            except OSError:
                time.sleep(0.2)
        self.fail('test server did not start')

    @staticmethod
    def kill(pid):
        try:
            root = psutil.Process(pid)
            tree = [root, *root.children(recursive=True)]
        except psutil.Error:
            return
        for p in tree:
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(tree, timeout=10)  # Windows frees the working folder only after exit

    def find(self, data, port):
        return next((i for i in data['processes'] if any(p['port'] == port for p in i['ports'])), None)

    def test_server_in_project_is_listed_with_http_title(self):
        _, port = self.serve(self.project)
        data = services.services(self.cfg, str(self.project))
        item = self.find(data, port)
        self.assertIsNotNone(item, data)
        self.assertEqual(Path(item['project']), self.project)
        self.assertEqual(item['ports'][0]['http'], {'scheme': 'http', 'status': 200, 'title': 'Тестовый сайт'})
        self.assertFalse(item['ports'][0]['network'])
        self.assertFalse(item['system'])
        self.assertEqual(item['launcher']['kind'], 'webapp')  # the test process plays the backend here

    def test_path_in_arguments_counts_and_outside_is_hidden(self):
        _, inside = self.serve(self.outside, '--directory', str(self.project))
        _, outside = self.serve(self.outside)
        data = services.services(self.cfg, str(self.project))
        self.assertIsNotNone(self.find(data, inside))
        self.assertIsNone(self.find(data, outside))

    def test_all_projects_groups_by_first_level_folder(self):
        nested = self.project / 'backend'
        nested.mkdir()
        _, port = self.serve(nested)
        data = services.services(self.cfg, None)
        self.assertEqual(data['scope'], 'all')
        self.assertEqual(Path(self.find(data, port)['project']), self.project)

    def test_stop_kills_service_with_same_kind_parent(self):
        parent, port = self.serve(self.project, wrapper=True)
        item = self.find(services.services(self.cfg, str(self.project), probe=False), port)
        self.assertNotEqual(item['pid'], parent.pid)
        result = services.stop_process(self.cfg, str(self.project), item['pid'])
        self.assertIn(parent.pid, result['stopped'])
        parent.wait(10)
        self.assertFalse(psutil.pid_exists(item['pid']) and psutil.Process(item['pid']).is_running())
        self.assertIsNone(self.find(services.services(self.cfg, str(self.project), probe=False), port))

    def test_stop_refuses_foreign_and_missing_processes(self):
        proc, _ = self.serve(self.outside)
        with self.assertRaises(AppError) as raised:
            services.stop_process(self.cfg, str(self.project), proc.pid)
        self.assertEqual(STATUS_CODES[type(raised.exception)], 404)
        self.assertIsNone(proc.poll())

    def test_webapp_itself_and_its_browser_are_system(self):
        protected = {os.getpid()}
        data_dir = services._norm(str(self.cfg.data_dir))
        me = {'pid': os.getpid(), 'name': 'python.exe', 'cmdline': []}
        edge = {'pid': 1, 'name': 'msedge.exe', 'cmdline': ['msedge.exe', f'--user-data-dir={self.cfg.data_dir / "browser"}']}
        cli = {'pid': 2, 'name': 'claude.exe', 'cmdline': []}
        dev = {'pid': 3, 'name': 'node.exe', 'cmdline': ['node', str(self.project / 'vite.js')]}
        self.assertEqual(services._role(me, protected, data_dir), 'Этот WebApp')
        self.assertEqual(services._role(edge, protected, data_dir), 'Браузер WebApp')
        self.assertEqual(services._role(cli, protected, data_dir), 'Claude CLI')
        self.assertIsNone(services._role(dev, protected, data_dir))

    def test_docker_compose_containers_of_project(self):
        rows = [
            {'ID': 'a' * 64, 'Names': 'site-db-1', 'Image': 'postgres:16', 'Status': 'Up 5 minutes',
             'Labels': f'com.docker.compose.project=site,com.docker.compose.service=db,com.docker.compose.project.working_dir={self.project}',
             'Ports': '0.0.0.0:5432->5432/tcp, [::]:5432->5432/tcp, 6379/tcp'},
            {'ID': 'b' * 64, 'Names': 'other', 'Image': 'nginx', 'Status': 'Up',
             'Labels': f'com.docker.compose.project.working_dir={self.outside}', 'Ports': '0.0.0.0:8080->80/tcp'},
            {'ID': 'c' * 64, 'Names': 'plain', 'Image': 'redis', 'Status': 'Up', 'Labels': '', 'Ports': ''},
        ]
        with patch.object(services, '_docker_ps', return_value={'state': 'on', 'containers': rows}):
            data = services.services(self.cfg, str(self.project))
        self.assertEqual(data['docker'], 'on')
        self.assertEqual([c['name'] for c in data['containers']], ['site-db-1'])
        container = data['containers'][0]
        self.assertEqual((container['service'], container['compose']), ('db', 'site'))
        self.assertEqual(container['ports'], [{'port': 5432, 'hosts': ['0.0.0.0', '::'], 'network': True, 'http': None}])

    def test_container_id_is_validated(self):
        for bad in ('--all', 'abc', 'g' * 12):
            with self.subTest(bad=bad), self.assertRaises(AppError):
                services.stop_container(self.cfg, str(self.project), bad)

    def test_project_path_must_be_allowed(self):
        cfg = SimpleNamespace(project_roots=(str(self.allowed),), data_dir=self.cfg.data_dir)
        cfg.path_allowed = lambda path: Config.path_allowed(cfg, path)
        with self.assertRaises(AppError) as raised:
            services.services(cfg, str(self.outside))
        self.assertEqual(STATUS_CODES[type(raised.exception)], 403)


if __name__ == '__main__':
    unittest.main()
