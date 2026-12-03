"""Git для панели инструментов: статус, ветки, история и основные операции с репозиторием.

Все команды выполняются списком аргументов (без оболочки) в корне репозитория, который
обязан лежать в разрешённых папках. Git не должен ничего спрашивать: запросы пароля
отключены, а зависшая команда прерывается по тайм-ауту.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException

from . import filesystem

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
LOCAL_TIMEOUT = 30
COMMIT_TIMEOUT = 180  # хуки pre-commit бывают долгими
NETWORK_TIMEOUT = 180
FILE_LIMIT = 2000
PATCH_LIMIT = 512 * 1024
LOG_LIMIT = 100
HASH = re.compile(r'^[0-9a-fA-F]{4,64}$')

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


HINTS = (
    (('would be overwritten by checkout', 'would be overwritten by merge', 'would be overwritten by switch'),
     'Незакоммиченные изменения мешают операции. Закоммитьте их или спрячьте в stash.'),
    (('Not possible to fast-forward', 'Diverging branches', 'have diverged'),
     'Локальная и удалённая ветки разошлись. Pull без слияния невозможен — нужен merge или rebase.'),
    (('There is no tracking information',), 'У ветки нет связанной удалённой ветки.'),
    (('fetch first', 'non-fast-forward', '[rejected]'),
     'Удалённая ветка ушла вперёд. Сначала заберите изменения (Pull).'),
    (('Authentication failed', 'could not read Username', 'Permission denied (publickey)', 'terminal prompts disabled'),
     'Git не смог авторизоваться. Проверьте доступ к удалённому репозиторию на ПК.'),
    (('not fully merged',), 'Ветка не слита с текущей. Удалить её можно только принудительно.'),
    (('nothing to commit', 'no changes added to commit'), 'Нет изменений для коммита.'),
    (('Please tell me who you are', 'unable to auto-detect email'), 'В git не заданы user.name и user.email.'),
    (('already exists',), 'Такое имя уже занято.'),
    (('cannot delete branch', 'Cannot delete branch'), 'Нельзя удалить текущую ветку или ветку, открытую в другой рабочей копии.'),
    (('dubious ownership',), 'Git не доверяет этой папке: она принадлежит другому пользователю Windows (safe.directory).'),
    (('CONFLICT', 'unmerged', 'needs merge'), 'Есть конфликт. Разрешите его в файлах и закоммитьте результат.'),
    (('Could not resolve host', 'unable to access', 'Connection timed out', 'Could not read from remote'),
     'Нет связи с удалённым репозиторием.'),
)


def _env() -> dict:
    env = dict(os.environ)
    # Сообщения git — на английском: по ним панель узнаёт типичные ошибки и добавляет пояснение.
    env.update(GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never', GIT_OPTIONAL_LOCKS='0',
               GIT_PAGER='cat', PAGER='cat', GIT_EDITOR='true', LANGUAGE='C', LC_MESSAGES='C')
    return env


def _explain(message: str) -> str:
    hint = next((text for needles, text in HINTS if any(n in message for n in needles)), None)
    return f'{hint}\n\n{message}' if hint else message


def _command(args) -> list[str]:
    return ['git', '-c', 'core.quotepath=false', '-c', 'color.ui=never', *args]


def _run(root: Path, args, *, timeout: float = LOCAL_TIMEOUT, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    io = {'input': stdin} if stdin is not None else {'stdin': subprocess.DEVNULL}
    try:
        return subprocess.run(_command(args), cwd=root, capture_output=True, timeout=timeout,
                              env=_env(), creationflags=NO_WINDOW, **io)
    except FileNotFoundError:
        raise HTTPException(500, 'Git не найден на ПК') from None
    except subprocess.TimeoutExpired:
        raise HTTPException(504, 'Git не ответил вовремя. Возможно, он ждёт пароль или подтверждение на ПК.') from None


def _text(data: bytes) -> str:
    return data.decode('utf-8', 'replace')


def _failure(proc: subprocess.CompletedProcess) -> str:
    text = _text(proc.stderr or b'') + '\n' + _text(proc.stdout or b'')
    lines = [line.rstrip() for line in text.splitlines()
             if line.strip() and not line.startswith(('hint:', 'warning: in the working copy'))]
    return '\n'.join(lines[-15:])[:3000] or f'Git завершился с кодом {proc.returncode}'


def _git(root: Path, *args, timeout: float = LOCAL_TIMEOUT, stdin: bytes | None = None) -> str:
    proc = _run(root, args, timeout=timeout, stdin=stdin)
    if proc.returncode:
        raise HTTPException(409, _explain(_failure(proc)))
    return _text(proc.stdout)


def _ok(root: Path, *args) -> bool:
    return _run(root, args).returncode == 0


def _limited(root: Path, args, limit: int = PATCH_LIMIT) -> tuple[str, bool]:
    """Большой дифф читаем только до предела, чтобы не держать мегабайты в памяти."""
    try:
        proc = subprocess.Popen(_command(args), cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL, env=_env(), creationflags=NO_WINDOW)
    except FileNotFoundError:
        raise HTTPException(500, 'Git не найден на ПК') from None
    expired = threading.Event()

    def stop():
        expired.set()
        proc.kill()

    timer = threading.Timer(LOCAL_TIMEOUT, stop)
    timer.start()
    try:
        data = proc.stdout.read(limit + 1)
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
        proc.stdout.close()
        proc.wait()
    if expired.is_set():
        raise HTTPException(504, 'Git не ответил вовремя')
    return _text(data[:limit]), len(data) > limit


# ---------- репозиторий ----------

def _repo(cfg, value: str) -> tuple[Path, Path]:
    """Корень рабочей копии и каталог .git для любой папки или файла внутри репозитория."""
    path = filesystem.checked_path(cfg, value)
    if path.is_file():
        path = path.parent
    proc = _run(path, ['rev-parse', '--show-toplevel', '--absolute-git-dir'])
    if proc.returncode:
        message = _failure(proc)
        if 'safe.directory' in message:
            raise HTTPException(409, _explain(message))
        raise HTTPException(404, 'Папка не находится в git-репозитории')
    lines = _text(proc.stdout).splitlines()
    if len(lines) < 2 or not lines[0].strip():
        raise HTTPException(404, 'Папка не находится в git-репозитории')
    root = Path(lines[0].strip()).resolve()
    if not cfg.path_allowed(str(root)):
        raise HTTPException(403, 'Репозиторий находится вне разрешённых папок')
    return root, Path(lines[1].strip())


def repo_root(cfg, value: str) -> Path:
    return _repo(cfg, value)[0]


@contextmanager
def _exclusive(root: Path):
    key = os.path.normcase(str(root))
    with _locks_guard:
        lock = _locks.setdefault(key, threading.Lock())
    if not lock.acquire(timeout=1):
        raise HTTPException(409, 'В этом репозитории ещё выполняется другая операция git')
    try:
        yield
    finally:
        lock.release()


def _has_head(root: Path) -> bool:
    return _ok(root, 'rev-parse', '--verify', '--quiet', 'HEAD^{commit}')


def _remotes(root: Path) -> list[str]:
    return [line.strip() for line in _git(root, 'remote').splitlines() if line.strip()]


def _branch_name(root: Path, name: str) -> str:
    name = (name or '').strip()
    if not name or name.startswith('-') or len(name) > 250 or not _ok(root, 'check-ref-format', '--branch', name):
        raise HTTPException(400, f'Недопустимое имя ветки: {name or "пусто"}')
    return name


def _revision(root: Path, value: str) -> str:
    value = (value or '').strip()
    if (not value or value.startswith('-') or len(value) > 250 or any(ord(ch) < 33 for ch in value)
            or not _ok(root, 'rev-parse', '--verify', '--quiet', '--end-of-options', value + '^{commit}')):
        raise HTTPException(400, f'Не найдена ревизия: {value or "пусто"}')
    return value


def _rel_files(root: Path, files) -> list[str]:
    """Пути файлов из статуса: относительные и только внутри рабочей копии."""
    result = []
    for value in files or []:
        if not isinstance(value, str) or not value.strip() or '\0' in value:
            raise HTTPException(400, 'Недопустимый путь файла')
        rel = value.replace('\\', '/').strip()
        if rel.startswith('/') or re.match(r'^[A-Za-z]:', rel):
            raise HTTPException(400, f'Недопустимый путь файла: {value}')
        # Без resolve(): закоммиченная ссылка может указывать наружу, но сам путь остаётся в репозитории
        target = os.path.normpath(root / rel)
        if os.path.normcase(target) == os.path.normcase(str(root)) or \
                os.path.normcase(os.path.commonpath([target, str(root)])) != os.path.normcase(str(root)):
            raise HTTPException(400, f'Файл вне репозитория: {value}')
        result.append(rel)
    if len(result) > 500:
        raise HTTPException(400, 'Слишком много файлов за раз')
    return result


def _head_branch(git_dir: Path) -> str | None:
    try:
        head = (git_dir / 'HEAD').read_text('utf-8', 'replace').strip()
    except OSError:
        return None
    return head[16:] if head.startswith('ref: refs/heads/') else head[:7] or None


def _find_repo(cfg, value: str) -> dict | None:
    """Ближайший репозиторий вверх по дереву без запуска git — для быстрого списка."""
    try:
        path = Path(value).resolve()
    except (OSError, ValueError, RuntimeError):
        return None
    while cfg.path_allowed(str(path)):
        marker = path / '.git'
        try:
            if marker.is_dir():
                return {'root': str(path), 'name': path.name or str(path), 'branch': _head_branch(marker)}
            if marker.is_file():
                text = marker.read_text('utf-8', 'replace').strip()
                git_dir = Path(text[7:].strip()) if text.startswith('gitdir:') else None
                if git_dir and not git_dir.is_absolute():
                    git_dir = path / git_dir
                return {'root': str(path), 'name': path.name or str(path),
                        'branch': _head_branch(git_dir) if git_dir else None}
        except OSError:
            return None
        if path.parent == path:
            break
        path = path.parent
    return None


def repos(cfg, paths: list[str]) -> list[dict]:
    """Репозитории из папок чатов и проектов."""
    candidates = [p for p in (paths or [])[:200] if isinstance(p, str) and p.strip()]
    for root in cfg.project_roots:
        if root == '*':
            continue
        base = Path(root)
        candidates.append(str(base))
        try:
            candidates += [str(d) for d in sorted(base.iterdir(), key=lambda d: d.name.lower())
                           if d.is_dir() and not d.name.startswith('.')]
        except OSError:
            continue
    seen, result = set(), []
    for value in candidates:
        if not cfg.path_allowed(value):
            continue
        repo = _find_repo(cfg, value)
        if repo and (key := os.path.normcase(repo['root'])) not in seen:
            seen.add(key)
            result.append(repo)
    return result


# ---------- чтение ----------

def _parse_status(out: str) -> dict:
    info = {'oid': None, 'branch': None, 'upstream': None, 'ahead': 0, 'behind': 0}
    files = []
    records = out.split('\0')
    i = 0
    while i < len(records):
        record = records[i]
        i += 1
        if not record:
            continue
        if record.startswith('# '):
            key, _, value = record[2:].partition(' ')
            if key == 'branch.oid':
                info['oid'] = None if value == '(initial)' else value
            elif key == 'branch.head':
                info['branch'] = None if value == '(detached)' else value
            elif key == 'branch.upstream':
                info['upstream'] = value
            elif key == 'branch.ab' and (m := re.match(r'\+(\d+) -(\d+)', value)):
                info['ahead'], info['behind'] = int(m[1]), int(m[2])
            continue
        kind, orig = record[0], None
        if kind == '1':
            parts = record.split(' ', 8)
        elif kind == '2':
            parts = record.split(' ', 9)
            orig = records[i] if i < len(records) else None
            i += 1
        elif kind == 'u':
            parts = record.split(' ', 10)
        elif kind == '?':
            parts = ['?', '??', record[2:]]
        else:
            continue
        xy, path = parts[1], parts[-1]
        files.append({'path': path, 'orig': orig, 'x': xy[0], 'y': xy[1],
                      'staged': kind in '12' and xy[0] != '.',
                      'unstaged': kind in '?u' or xy[1] != '.',
                      'untracked': kind == '?', 'conflict': kind == 'u'})
    return {**info, 'files': files}


def _operation(git_dir: Path) -> str | None:
    if (git_dir / 'rebase-merge').exists() or (git_dir / 'rebase-apply').exists():
        return 'rebase'
    for name, label in (('MERGE_HEAD', 'merge'), ('CHERRY_PICK_HEAD', 'cherry-pick'), ('REVERT_HEAD', 'revert')):
        if (git_dir / name).exists():
            return label
    return None


def _stashes(root: Path) -> list[dict]:
    out = _git(root, 'stash', 'list', '--format=%gd%x1f%ct%x1f%gs')
    result = []
    for line in out.splitlines():
        ref, _, rest = line.partition('\x1f')
        stamp, _, subject = rest.partition('\x1f')
        if m := re.fullmatch(r'stash@\{(\d+)\}', ref):
            result.append({'index': int(m[1]), 'date': int(stamp or 0), 'subject': subject})
    return result


def _status(root: Path, git_dir: Path) -> dict:
    data = _parse_status(_git(root, 'status', '--porcelain=v2', '--branch', '-z', '--untracked-files=normal'))
    files = data.pop('files')
    return {'root': str(root), 'name': root.name or str(root), **data,
            'files': files[:FILE_LIMIT], 'truncated': len(files) > FILE_LIMIT, 'total': len(files),
            'operation': _operation(git_dir), 'stashes': _stashes(root), 'remotes': _remotes(root)}


def status(cfg, value: str) -> dict:
    return _status(*_repo(cfg, value))


def branches(cfg, value: str) -> dict:
    root = repo_root(cfg, value)
    remotes = sorted(_remotes(root), key=len, reverse=True)
    fmt = ('%(refname)%00%(objectname:short)%00%(upstream:short)%00%(upstream:track,nobracket)'
           '%00%(committerdate:unix)%00%(HEAD)%00%(subject)')
    out = _git(root, 'for-each-ref', f'--format={fmt}', '--sort=-committerdate', 'refs/heads', 'refs/remotes')
    local, remote = [], []
    for line in out.splitlines():
        parts = line.split('\0')
        if len(parts) < 7:
            continue
        ref, short, upstream, track, stamp, head, subject = parts[:7]
        entry = {'hash': short, 'date': int(stamp or 0), 'subject': subject}
        if ref.startswith('refs/heads/'):
            ahead = re.search(r'ahead (\d+)', track)
            behind = re.search(r'behind (\d+)', track)
            local.append({**entry, 'name': ref[11:], 'current': head == '*', 'upstream': upstream or None,
                          'ahead': int(ahead[1]) if ahead else 0, 'behind': int(behind[1]) if behind else 0,
                          'gone': track == 'gone'})
        elif ref.startswith('refs/remotes/') and not ref.endswith('/HEAD'):
            name = ref[13:]
            owner = next((r for r in remotes if name.startswith(r + '/')), name.split('/', 1)[0])
            remote.append({**entry, 'name': name, 'remote': owner, 'short': name[len(owner) + 1:]})
    names = {b['name'] for b in local}
    tracked = {b['upstream'] for b in local if b['upstream']}
    for b in remote:
        b['local'] = b['short'] if b['short'] in names else None
        b['tracked'] = b['name'] in tracked
    current = next((b['name'] for b in local if b['current']), None)
    return {'current': current, 'local': local, 'remote': remote}


def log(cfg, value: str, ref: str | None = None, skip: int = 0, limit: int = 50) -> dict:
    root = repo_root(cfg, value)
    limit = max(1, min(LOG_LIMIT, limit))
    if not _has_head(root):
        return {'commits': [], 'more': False}
    args = ['log', f'-n{limit + 1}', f'--skip={max(0, skip)}', '--format=%H%x1f%h%x1f%an%x1f%ae%x1f%ct%x1f%P%x1f%D%x1f%s%x1e']
    if ref:
        args += ['--end-of-options', _revision(root, ref)]
    out = _git(root, *args, '--')
    commits = []
    for record in out.split('\x1e'):
        parts = record.strip('\n').split('\x1f')
        if len(parts) < 8:
            continue
        full, short, author, email, stamp, parents, refs, subject = parts[:8]
        commits.append({'hash': full, 'short': short, 'author': author, 'email': email, 'date': int(stamp or 0),
                        'parents': parents.split(), 'refs': [r for r in refs.split(', ') if r], 'subject': subject})
    more = len(commits) > limit
    commits = commits[:limit]
    # Коммиты, которых нет ни в одной удалённой ветке, ещё не отправлены
    if commits and _remotes(root):
        tip = _revision(root, ref) if ref else 'HEAD'  # проверенная ревизия не начинается с «-»
        unpushed = set(_git(root, 'rev-list', '-n500', tip, '--not', '--remotes', '--').split())
        for c in commits:
            c['unpushed'] = c['hash'] in unpushed
    return {'commits': commits, 'more': more}


def show(cfg, value: str, commit: str) -> dict:
    root = repo_root(cfg, value)
    kind = _run(root, ['cat-file', '-t', commit]) if HASH.match(commit or '') else None
    if not kind or kind.returncode or _text(kind.stdout).strip() != 'commit':
        raise HTTPException(404, 'Коммит не найден')
    head = _git(root, 'show', '-s', '--format=%H%x1f%an%x1f%ae%x1f%ct%x1f%P%x1f%D%x1f%B', commit, '--')
    full, author, email, stamp, parents, refs, body = (head.split('\x1f', 6) + [''] * 7)[:7]
    patch, truncated = _limited(root, ['show', '--format=', '--patch', '-M', '--diff-merges=first-parent', commit, '--'])
    return {'hash': full, 'author': author, 'email': email, 'date': int(stamp or 0), 'parents': parents.split(),
            'refs': [r for r in refs.split(', ') if r], 'message': body.strip(), 'patch': patch, 'truncated': truncated}


def diff(cfg, value: str, file: str, orig: str | None = None, untracked: bool = False) -> dict:
    """Изменения файла относительно последнего коммита: и подготовленные, и нет."""
    root = repo_root(cfg, value)
    files = _rel_files(root, [file] + ([orig] if orig else []))
    if untracked:
        if file.endswith(('/', '\\')):
            return {'patch': '', 'truncated': False, 'directory': True}
        patch, truncated = _limited(root, ['diff', '--no-index', '--', '/dev/null', files[0]])
    else:
        base = 'HEAD' if _has_head(root) else _git(root, 'hash-object', '-t', 'tree', '--stdin', stdin=b'').strip()
        patch, truncated = _limited(root, ['--literal-pathspecs', 'diff', '-M', base, '--', *reversed(files)])
    return {'patch': patch, 'truncated': truncated, 'directory': False}


# ---------- изменения ----------

def checkout(cfg, value: str, branch: str, track: str | None = None, create: bool = False,
             start: str | None = None, stash: bool = False) -> dict:
    root, git_dir = _repo(cfg, value)
    with _exclusive(root):
        name = _branch_name(root, branch)
        if create:
            args = ['switch', '-c', name] + ([_revision(root, start)] if start else [])
        elif track:
            if track.startswith('-') or not _ok(root, 'show-ref', '--verify', '--quiet', f'refs/remotes/{track}'):
                raise HTTPException(400, f'Удалённая ветка не найдена: {track}')
            exists = _ok(root, 'show-ref', '--verify', '--quiet', f'refs/heads/{name}')
            args = ['switch', name] if exists else ['switch', '-c', name, '--track', track]
        else:
            args = ['switch', name]
        stashed = False
        if stash and _parse_status(_git(root, 'status', '--porcelain=v2', '-z'))['files']:
            _git(root, 'stash', 'push', '--include-untracked', '-m', f'WebApp: перед переключением на {name}')
            stashed = True
        proc = _run(root, args)
        if proc.returncode:
            message = _failure(proc)
            if stashed:  # вернуть рабочую копию как было
                restore = _run(root, ['stash', 'pop', '--index'])
                if restore.returncode:
                    message += '\n\nИзменения остались в stash: ' + _failure(restore)
            raise HTTPException(409, message)
        return {'status': _status(root, git_dir), 'stashed': stashed}


def delete_branch(cfg, value: str, branch: str, force: bool = False) -> dict:
    root, git_dir = _repo(cfg, value)
    with _exclusive(root):
        _git(root, 'branch', '-D' if force else '-d', _branch_name(root, branch))
        return {'status': _status(root, git_dir)}


def sync(cfg, value: str, op: str) -> dict:
    root, git_dir = _repo(cfg, value)
    with _exclusive(root):
        if op == 'fetch':
            if not _remotes(root):
                raise HTTPException(409, 'У репозитория нет удалённого репозитория (remote)')
            out = _git(root, 'fetch', '--all', '--prune', timeout=NETWORK_TIMEOUT)
        elif op == 'pull':
            out = _git(root, 'pull', '--ff-only', timeout=NETWORK_TIMEOUT)
        elif op == 'push':
            info = _parse_status(_git(root, 'status', '--porcelain=v2', '--branch', '-z', '--untracked-files=no'))
            if not info['branch']:
                raise HTTPException(409, 'HEAD не на ветке — отправлять нечего')
            if info['upstream']:
                out = _git(root, 'push', timeout=NETWORK_TIMEOUT)
            else:
                remotes = _remotes(root)
                if not remotes:
                    raise HTTPException(409, 'У репозитория нет удалённого репозитория (remote)')
                remote = 'origin' if 'origin' in remotes else remotes[0]
                out = _git(root, 'push', '-u', remote, 'HEAD', timeout=NETWORK_TIMEOUT)
        else:
            raise HTTPException(400, 'Неизвестная операция')
        return {'status': _status(root, git_dir), 'output': out.strip()[-2000:]}


def stage(cfg, value: str, files: list[str], add: bool) -> dict:
    root, git_dir = _repo(cfg, value)
    with _exclusive(root):
        paths = _rel_files(root, files) or ['.']
        if add:
            _git(root, '--literal-pathspecs', 'add', '-A', '--', *paths)
        elif _has_head(root):
            _git(root, '--literal-pathspecs', 'restore', '--staged', '--', *paths)
        else:
            _git(root, '--literal-pathspecs', 'rm', '--cached', '-r', '-q', '--', *paths)
        return {'status': _status(root, git_dir)}


def commit(cfg, value: str, message: str, all_changes: bool = False) -> dict:
    root, git_dir = _repo(cfg, value)
    text = (message or '').replace('\r\n', '\n').strip()
    if not text:
        raise HTTPException(400, 'Напишите сообщение коммита')
    if len(text) > 20000:
        raise HTTPException(400, 'Сообщение коммита слишком длинное')
    with _exclusive(root):
        if all_changes:
            _git(root, 'add', '-A')
        _git(root, 'commit', '-F', '-', stdin=(text + '\n').encode('utf-8'), timeout=COMMIT_TIMEOUT)
        short = _git(root, 'rev-parse', '--short', 'HEAD').strip()
        return {'status': _status(root, git_dir), 'commit': short}


def stash(cfg, value: str, action: str, index: int = 0, message: str = '') -> dict:
    root, git_dir = _repo(cfg, value)
    if not 0 <= index < 100000:
        raise HTTPException(400, 'Неверный номер stash')
    with _exclusive(root):
        if action == 'push':
            text = (message or '').strip()[:500]
            _git(root, 'stash', 'push', '--include-untracked', *(['-m', text] if text else []))
        elif action in ('pop', 'apply'):
            # Сначала с --index: подготовленные файлы остаются подготовленными
            proc = _run(root, ['stash', action, '--index', f'stash@{{{index}}}'])
            if proc.returncode:
                message = _failure(proc)
                if 'without --index' not in message:
                    raise HTTPException(409, _explain(message))
                _git(root, 'stash', action, f'stash@{{{index}}}')
        elif action == 'drop':
            _git(root, 'stash', 'drop', f'stash@{{{index}}}')
        else:
            raise HTTPException(400, 'Неизвестное действие')
        return {'status': _status(root, git_dir)}
