"""Локальные службы проектов: процессы, которые слушают TCP-порты, и контейнеры docker compose.

Процесс относится к проекту, если его рабочая папка, исполняемый файл или путь в командной
строке лежит внутри папки проекта. Неважно, кто его запустил: агент из WebApp или человек.
Сам WebApp, его супервизор и встроенный браузер помечаются служебными и не останавливаются.
"""
from __future__ import annotations

import html
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil

from app.core import exceptions as errors
from app.core.config import norm_path

from . import filesystem

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
# Порты, где HTTP-запрос бесполезен или раздражает службу (СУБД, брокеры, системные).
NOT_HTTP = {21, 22, 23, 25, 53, 110, 135, 139, 143, 445, 993, 995, 1433, 1521, 2181, 3306, 3389,
            5432, 5672, 6379, 9042, 9092, 11211, 27017}
SHELLS = {'cmd.exe', 'powershell.exe', 'pwsh.exe', 'bash.exe', 'sh.exe', 'zsh.exe', 'wsl.exe', 'conhost.exe',
          'windowsterminal.exe', 'openconsole.exe', 'explorer.exe', 'code.exe', 'cursor.exe', 'bash', 'sh', 'zsh'}
AGENTS = (('claude', 'Claude'), ('codex', 'Codex'))
PROBE_TTL = 30
DOCKER_TTL = 8

_probe_cache: dict[tuple, tuple[float, dict | None]] = {}
_probe_lock = threading.Lock()
_docker_cache: dict = {'at': 0.0, 'data': None}
_docker_lock = threading.Lock()


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip('\\/') + os.sep)


def _paths(cmdline: list[str]):
    """Абсолютные пути из аргументов, в том числе из --opt=путь."""
    for arg in cmdline:
        for part in {arg, arg.split('=', 1)[-1]}:
            part = part.strip().strip('"\'')
            if len(part) > 2 and os.path.isabs(part):
                yield part


def _process(pid: int) -> dict | None:
    try:
        proc = psutil.Process(pid)
        with proc.oneshot():
            info = {'pid': pid, 'name': proc.name(), 'ppid': proc.ppid(), 'started': proc.create_time()}
            for key, getter in (('exe', proc.exe), ('cwd', proc.cwd), ('cmdline', proc.cmdline)):
                try:
                    info[key] = getter()
                except (psutil.AccessDenied, psutil.ZombieProcess, OSError):
                    info[key] = [] if key == 'cmdline' else ''
        return info
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError):
        return None


def _owner(info: dict, roots: list[str]) -> tuple[str, str] | None:
    """(корень, путь) — по рабочей папке, затем по исполняемому файлу и аргументам."""
    for value in (info['cwd'], info['exe'], *_paths(info['cmdline'])):
        if not value:
            continue
        path = _norm(value)
        for root in roots:
            if _inside(path, root):
                return root, path
    return None


def _project(root: str, path: str, single: bool) -> str:
    """В режиме «все проекты» служба относится к папке первого уровня внутри корня."""
    if single or path == root:
        return root
    first = path[len(root.rstrip('\\/')) + 1:].split(os.sep, 1)[0]
    return os.path.join(root, first) if first else root


def _roots(cfg, value: str | None) -> tuple[list[str], dict[str, str], bool]:
    """Нормализованные корни, их исходное написание и признак «один проект»."""
    if value:
        path = filesystem.checked_path(cfg, value)
        if not path.is_dir():
            path = path.parent
        roots = [str(path)]
    else:
        roots = [r for r in cfg.project_roots if r != '*' and os.path.isdir(r)]
    shown = {}
    for root in roots:
        shown[_norm(norm_path(root))] = str(Path(root).resolve())
    return list(shown), shown, bool(value)


def _protected(cfg) -> tuple[set[int], str]:
    me = psutil.Process(os.getpid())
    pids = {me.pid}
    try:
        pids |= {p.pid for p in me.parents()}  # супервизор и всё, что над ним
    except psutil.Error:
        pass
    return pids, _norm(str(cfg.data_dir))


def _role(info: dict, protected: set[int], data_dir: str) -> str | None:
    """Служебные процессы: сам WebApp, его супервизор, встроенный браузер и CLI агентов."""
    name = info['name'].lower()
    if info['pid'] == os.getpid():
        return 'Этот WebApp'
    if info['pid'] in protected:
        return 'Супервизор WebApp'
    agent = next((label for key, label in AGENTS if name.startswith(key)), None)
    if agent:
        return f'{agent} CLI'
    if any(_inside(_norm(p), data_dir) for p in _paths(info['cmdline'])):
        return 'Браузер WebApp' if name in ('msedge.exe', 'chrome.exe') else 'Служба WebApp'
    return None


def _launcher(pid: int, protected: set[int]) -> dict:
    """Кто запустил: агент через WebApp, агент в терминале или человек."""
    try:
        parents = psutil.Process(pid).parents()
    except psutil.Error:
        return {'kind': 'user', 'agent': None}
    agent = None
    for parent in parents:
        try:
            name = parent.name().lower()
        except psutil.Error:
            continue
        agent = next((label for key, label in AGENTS if name.startswith(key)), None)
        if agent:
            break
    webapp = os.getpid() in {p.pid for p in parents}
    return {'kind': 'webapp' if webapp else 'agent' if agent else 'user', 'agent': agent}


def _probe_one(host: str, port: int) -> dict | None:
    target = '::1' if host in ('::', '::1') else '127.0.0.1' if host in ('0.0.0.0', '', '127.0.0.1') else host
    for scheme in ('http', 'https'):
        conn = None
        try:
            if scheme == 'http':
                conn = http.client.HTTPConnection(target, port, timeout=1.5)
            else:
                conn = http.client.HTTPSConnection(target, port, timeout=1.5, context=ssl._create_unverified_context())
            conn.request('GET', '/', headers={'User-Agent': 'WebApp-services-probe', 'Accept': 'text/html,*/*'})
            resp = conn.getresponse()
            body = resp.read(65536)
            match = re.search(rb'<title[^>]*>(.*?)</title>', body, re.I | re.S)
            title = html.unescape(match[1].decode('utf-8', 'replace')).strip()[:120] if match else None
            return {'scheme': scheme, 'status': resp.status, 'title': title or None}
        except (http.client.HTTPException, ConnectionError, ssl.SSLError):
            continue  # не HTTP — возможно, HTTPS
        except OSError:
            return None
        finally:
            if conn:
                conn.close()
    return None


def _probe(jobs: list[tuple[int, float, str, int]]) -> dict[tuple, dict | None]:
    """HTTP-проверка портов параллельно, результаты кешируются на 30 секунд."""
    now, result, todo = time.monotonic(), {}, []
    with _probe_lock:
        for key in jobs:
            hit = _probe_cache.get(key)
            if hit and now - hit[0] < PROBE_TTL:
                result[key] = hit[1]
            else:
                todo.append(key)
    if todo:
        with ThreadPoolExecutor(max_workers=min(8, len(todo))) as pool:
            for key, value in zip(todo, pool.map(lambda k: _probe_one(k[2], k[3]), todo)):
                result[key] = value
        with _probe_lock:
            for key in todo:
                _probe_cache[key] = (now, result[key])
            for key in [k for k, (at, _) in _probe_cache.items() if now - at > PROBE_TTL * 4]:
                del _probe_cache[key]
    return result


def _ports(addresses: set[tuple[str, int]]) -> list[dict]:
    by_port: dict[int, set[str]] = {}
    for host, port in addresses:
        by_port.setdefault(port, set()).add(host)
    return [{'port': port, 'hosts': sorted(hosts),
             'network': any(h not in ('127.0.0.1', '::1', 'localhost') for h in hosts)}
            for port, hosts in sorted(by_port.items())]


def _processes(cfg, roots: list[str], single: bool, probe: bool) -> list[dict]:
    protected, data_dir = _protected(cfg)
    listening: dict[int, set[tuple[str, int]]] = {}
    for conn in psutil.net_connections(kind='tcp'):
        if conn.status == psutil.CONN_LISTEN and conn.pid and conn.laddr:
            listening.setdefault(conn.pid, set()).add((conn.laddr.ip, conn.laddr.port))
    items = []
    for pid, addresses in listening.items():
        info = _process(pid)
        owner = info and _owner(info, roots)
        if not owner:
            continue
        root, path = owner
        role = _role(info, protected, data_dir)
        items.append({
            'kind': 'process', 'pid': pid, 'name': info['name'], 'exe': info['exe'], 'cwd': info['cwd'],
            'cmdline': ' '.join(info['cmdline'])[:2000], 'started': info['started'],
            'project': _project(root, path, single), 'ports': _ports(addresses),
            'launcher': _launcher(pid, protected), 'system': role is not None, 'role': role,
        })
    if probe:
        jobs = [(item['pid'], item['started'], port['hosts'][0], port['port'])
                for item in items if not item['system'] for port in item['ports'] if port['port'] not in NOT_HTTP]
        found = _probe(jobs)
        for item in items:
            for port in item['ports']:
                port['http'] = found.get((item['pid'], item['started'], port['hosts'][0], port['port']))
    items.sort(key=lambda i: (i['system'], min((p['port'] for p in i['ports']), default=0)))
    return items


# ---------- docker compose ----------

def _docker_ps() -> dict:
    """Запущенные контейнеры; если Docker не запущен, повторяем не чаще раза в DOCKER_TTL секунд."""
    with _docker_lock:
        if _docker_cache['data'] is not None and time.monotonic() - _docker_cache['at'] < DOCKER_TTL:
            return _docker_cache['data']
        docker = shutil.which('docker')
        data: dict = {'state': 'missing', 'containers': []}
        if docker:
            try:
                proc = subprocess.run([docker, 'ps', '--no-trunc', '--format', '{{json .}}'], capture_output=True,
                                      timeout=8, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
                if proc.returncode:
                    data = {'state': 'off', 'containers': []}
                else:
                    rows = []
                    for line in proc.stdout.decode('utf-8', 'replace').splitlines():
                        try:
                            rows.append(json.loads(line))
                        except ValueError:
                            continue
                    data = {'state': 'on', 'containers': rows}
            except (OSError, subprocess.TimeoutExpired):
                data = {'state': 'off', 'containers': []}
        _docker_cache.update(at=time.monotonic(), data=data)
        return data


def _labels(value: str) -> dict[str, str]:
    labels = {}
    for part in (value or '').split(','):
        key, sep, val = part.partition('=')
        if sep:
            labels[key.strip()] = val
        elif labels:  # запятая внутри значения предыдущей метки
            last = next(reversed(labels))
            labels[last] += ',' + part
    return labels


def _container_ports(value: str) -> list[dict]:
    by_port: dict[int, set[str]] = {}
    for part in (value or '').split(','):
        m = re.match(r'\s*(?:\[?([\d.:a-fA-F]*)\]?:)?(\d+)->(\d+)/tcp', part)
        if m:
            by_port.setdefault(int(m[2]), set()).add(m[1] or '0.0.0.0')
    return [{'port': port, 'hosts': sorted(hosts), 'network': any(h not in ('127.0.0.1', '::1') for h in hosts)}
            for port, hosts in sorted(by_port.items())]


def _containers(roots: list[str], single: bool, probe: bool) -> tuple[list[dict], str]:
    data = _docker_ps()
    items = []
    for row in data['containers']:
        labels = _labels(row.get('Labels', ''))
        workdir = labels.get('com.docker.compose.project.working_dir')
        if not workdir:
            continue
        path = _norm(workdir)
        root = next((r for r in roots if _inside(path, r)), None)
        if not root:
            continue
        items.append({'kind': 'container', 'id': row.get('ID', ''), 'name': row.get('Names', ''),
                      'image': row.get('Image', ''), 'status': row.get('Status', ''),
                      'service': labels.get('com.docker.compose.service'), 'compose': labels.get('com.docker.compose.project'),
                      'project': _project(root, path, single), 'ports': _container_ports(row.get('Ports', ''))})
    if probe and items:
        jobs = [(item['id'], 0, '127.0.0.1', port['port']) for item in items for port in item['ports'] if port['port'] not in NOT_HTTP]
        found = _probe(jobs)
        for item in items:
            for port in item['ports']:
                port['http'] = found.get((item['id'], 0, '127.0.0.1', port['port']))
    return items, data['state']


# ---------- API ----------

def services(cfg, value: str | None = None, probe: bool = True) -> dict:
    roots, shown, single = _roots(cfg, value)
    processes = _processes(cfg, roots, single, probe)
    containers, docker = _containers(roots, single, probe)
    real: dict[str, str] = dict(shown)
    for item in processes + containers:
        key = item['project']
        if key not in real:  # исходный регистр папки — для подписи
            try:
                real[key] = str(Path(key).resolve())
            except OSError:
                real[key] = key
        item['project'] = real[key]
    return {'scope': 'project' if single else 'all', 'roots': [shown[r] for r in roots],
            'processes': processes, 'containers': containers, 'docker': docker}


def stop_process(cfg, value: str | None, pid: int) -> dict:
    roots, _, single = _roots(cfg, value)
    item = next((i for i in _processes(cfg, roots, single, probe=False) if i['pid'] == pid), None)
    if not item:
        raise errors.NotFound('Служба уже остановлена или не относится к этому проекту')
    if item['system']:
        raise errors.AccessDenied(f'{item["role"]} останавливать нельзя')
    protected, _ = _protected(cfg)
    try:
        proc = psutil.Process(pid)
        name = proc.name().lower()
        top = proc
        # Перезапускающий родитель того же типа (uvicorn --reload, кластер node) остановится вместе с ней,
        # а терминал человека или агента — нет.
        for parent in proc.parents():
            parent_info = _process(parent.pid)
            if (not parent_info or parent.pid in protected or parent_info['name'].lower() in SHELLS
                    or parent_info['name'].lower() != name or not _owner(parent_info, roots)):
                break
            top = parent
        tree = [top, *top.children(recursive=True)]
    except psutil.NoSuchProcess:
        return {'stopped': []}
    except psutil.Error as exc:
        raise errors.AccessDenied(f'Нет доступа к процессу: {exc}') from None
    if any(p.pid in protected for p in tree):
        raise errors.AccessDenied('В дереве процессов есть сам WebApp — остановка отменена')
    for p in tree:
        try:
            p.terminate()
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            raise errors.AccessDenied(f'Нет прав остановить процесс {p.pid}. Возможно, он запущен от администратора.') from None
    _, alive = psutil.wait_procs(tree, timeout=5)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass
    return {'stopped': [p.pid for p in tree]}


def stop_container(cfg, value: str | None, container: str) -> dict:
    if not re.fullmatch(r'[0-9a-f]{12,64}', container or ''):
        raise errors.InvalidInput('Неверный идентификатор контейнера')
    roots, _, single = _roots(cfg, value)
    with _docker_lock:
        _docker_cache['data'] = None  # свежий список
    items, _ = _containers(roots, single, probe=False)
    if not any(i['id'] == container or i['id'].startswith(container) for i in items):
        raise errors.NotFound('Контейнер уже остановлен или не относится к этому проекту')
    docker = shutil.which('docker')
    try:
        proc = subprocess.run([docker, 'stop', container], capture_output=True, timeout=60,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        raise errors.IntegrationTimeout('Docker не ответил вовремя') from None
    if proc.returncode:
        raise errors.Conflict(proc.stderr.decode('utf-8', 'replace').strip()[-1000:] or 'Docker не смог остановить контейнер')
    with _docker_lock:
        _docker_cache['data'] = None
    return {'stopped': [container]}
