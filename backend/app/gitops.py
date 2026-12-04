"""Git для панели инструментов: статус, ветки, история и основные операции с репозиторием.

Все команды выполняются списком аргументов (без оболочки) в корне репозитория, который
обязан лежать в разрешённых папках. Git не должен ничего спрашивать: запросы пароля
отключены, а зависшая команда прерывается по тайм-ауту.
"""
from __future__ import annotations

import os
import re
import shutil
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
LOG_LIMIT = 500
COMMIT_FILES_LIMIT = 3000
STASH_REF = re.compile(r'^stash@\{(\d{1,5})\}$')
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


def _run(root: Path, args, *, timeout: float = LOCAL_TIMEOUT, stdin: bytes | None = None,
         env: dict | None = None) -> subprocess.CompletedProcess:
    io = {'input': stdin} if stdin is not None else {'stdin': subprocess.DEVNULL}
    try:
        return subprocess.run(_command(args), cwd=root, capture_output=True, timeout=timeout,
                              env={**_env(), **(env or {})}, creationflags=NO_WINDOW, **io)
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
           '%00%(committerdate:unix)%00%(HEAD)%00%(subject)%00%(objectname)')
    out = _git(root, 'for-each-ref', f'--format={fmt}', '--sort=-committerdate', 'refs/heads', 'refs/remotes')
    local, remote = [], []
    for line in out.splitlines():
        parts = line.split('\0')
        if len(parts) < 7:
            continue
        ref, short, upstream, track, stamp, head, subject = parts[:7]
        entry = {'hash': short, 'oid': parts[7] if len(parts) > 7 else short, 'date': int(stamp or 0), 'subject': subject}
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
    tags = []
    tag_fmt = '%(refname:short)%00%(objectname)%00%(*objectname)%00%(creatordate:unix)%00%(subject)%00%(objecttype)'
    for line in _git(root, 'for-each-ref', f'--format={tag_fmt}', '--sort=-creatordate', 'refs/tags').splitlines():
        parts = line.split('\0')
        if len(parts) >= 6:
            name, oid, target, stamp, subject, kind = parts[:6]
            tags.append({'name': name, 'oid': target or oid, 'date': int(stamp or 0),
                         'subject': subject if kind == 'tag' else '', 'annotated': kind == 'tag'})
    urls: dict[str, str] = {}
    for line in _git(root, 'remote', '-v').splitlines():
        name, _, rest = line.partition('\t')
        if rest.endswith('(fetch)'):
            urls[name] = _redact(rest[:-7].strip())
    return {'current': current, 'local': local, 'remote': remote, 'tags': tags,
            'remotes': [{'name': r, 'url': urls.get(r, '')} for r in sorted(remotes)],
            'worktrees': _worktrees(cfg, root), 'submodules': _submodules(cfg, root)}


def _worktrees(cfg, root: Path) -> list[dict]:
    """Рабочие копии репозитория (git worktree): путь, ветка, можно ли открыть."""
    result, entry = [], None
    for line in _git(root, 'worktree', 'list', '--porcelain').splitlines() + ['']:
        if line.startswith('worktree '):
            path = Path(line[9:]).resolve()
            entry = {'path': str(path), 'branch': None, 'head': None, 'detached': False, 'locked': False,
                     'current': os.path.normcase(str(path)) == os.path.normcase(str(root)),
                     'allowed': cfg.path_allowed(str(path)), 'bare': False}
        elif entry is None:
            continue
        elif line.startswith('HEAD '):
            entry['head'] = line[5:]
        elif line.startswith('branch '):
            entry['branch'] = line[7:].removeprefix('refs/heads/')
        elif line == 'detached':
            entry['detached'] = True
        elif line == 'bare':
            entry['bare'] = True
        elif line.startswith('locked'):
            entry['locked'] = True
        elif not line:
            result.append(entry)
            entry = None
    return result


def _submodules(cfg, root: Path) -> list[dict]:
    """Подмодули верхнего уровня: путь, коммит и состояние (не загружен, сдвинут, конфликт)."""
    if not (root / '.gitmodules').is_file():
        return []
    proc = _run(root, ['submodule', 'status'])
    if proc.returncode:
        return []
    states = {'-': 'missing', '+': 'changed', 'U': 'conflict'}
    result = []
    for line in _text(proc.stdout).splitlines():
        if len(line) < 42:
            continue
        rest = line[1:].split(' ', 1)
        path = rest[1].rsplit(' (', 1)[0].strip() if len(rest) > 1 else ''
        full = (root / path).resolve()
        result.append({'path': path, 'abs': str(full), 'head': rest[0], 'state': states.get(line[0], 'ok'),
                       'allowed': cfg.path_allowed(str(full))})
    return result


def _redact(url: str) -> str:
    """Пароль или токен в адресе remote не показываем."""
    return re.sub(r'(://)[^/@]+@', r'\1***@', url)


SEARCH_MODES = ('message', 'author', 'content', 'hash')
LOG_FORMAT = '--format=%H%x1f%h%x1f%an%x1f%ae%x1f%at%x1f%P%x1f%D%x1f%s%x1f%cn%x1f%ct%x1e'


def _parse_log(out: str) -> list[dict]:
    commits = []
    for record in out.split('\x1e'):
        parts = record.strip('\n').split('\x1f')
        if len(parts) < 10:
            continue
        full, short, author, email, stamp, parents, refs, subject, committer, cstamp = parts[:10]
        commits.append({'hash': full, 'short': short, 'author': author, 'email': email, 'date': int(stamp or 0),
                        'committer': committer, 'cdate': int(cstamp or 0),
                        'parents': parents.split(), 'refs': [r for r in refs.split(', ') if r], 'subject': subject})
    return commits


def log(cfg, value: str, ref: str | None = None, skip: int = 0, limit: int = 50, all_refs: bool = False,
        search: str | None = None, mode: str = 'message', file: str | None = None) -> dict:
    """История: одна ветка или весь граф (все ветки, remotes и теги), с поиском и фильтром по файлу."""
    root = repo_root(cfg, value)
    limit = max(1, min(LOG_LIMIT, limit))
    if not _has_head(root):
        return {'commits': [], 'more': False}
    search = (search or '').strip()[:200]
    if mode not in SEARCH_MODES:
        raise HTTPException(400, 'Неизвестный режим поиска')
    if search and mode == 'hash':
        if not HASH.match(search):
            return {'commits': [], 'more': False}
        proc = _run(root, ['rev-parse', '--verify', '--quiet', '--end-of-options', search + '^{commit}'])
        if proc.returncode or skip:
            return {'commits': [], 'more': False}
        out = _git(root, 'log', '-n1', LOG_FORMAT, _text(proc.stdout).strip(), '--')
        return {'commits': _parse_log(out), 'more': False}
    args = ['log', f'-n{limit + 1}', f'--skip={max(0, skip)}', LOG_FORMAT]
    if all_refs:
        args += ['--date-order', '--branches', '--remotes', '--tags', 'HEAD']
    if search and mode == 'message':
        args += ['--regexp-ignore-case', '--fixed-strings', f'--grep={search}']
    elif search and mode == 'author':
        args += ['--regexp-ignore-case', '--fixed-strings', f'--author={search}']
    elif search and mode == 'content':
        args += [f'-S{search}']
    paths = _rel_files(root, [file]) if file else []
    if paths:
        args.append('--follow')
    if ref and not all_refs:
        args += ['--end-of-options', _revision(root, ref)]
    out = _git(root, *args, '--', *paths, timeout=NETWORK_TIMEOUT if search and mode == 'content' else LOCAL_TIMEOUT)
    commits = _parse_log(out)
    more = len(commits) > limit
    commits = commits[:limit]
    # Коммиты, которых нет ни в одной удалённой ветке, ещё не отправлены
    if commits and _remotes(root):
        tip = _revision(root, ref) if ref and not all_refs else 'HEAD'  # проверенная ревизия не начинается с «-»
        unpushed = set(_git(root, 'rev-list', '-n2000', tip, '--not', '--remotes', '--').split())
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


def _diff_options(context: int | None, ignore_ws: bool) -> list[str]:
    opts = [f'-U{max(0, min(int(context), 1000))}'] if context is not None else []
    return opts + (['--ignore-all-space'] if ignore_ws else [])


def _empty_tree(root: Path) -> str:
    return _git(root, 'hash-object', '-t', 'tree', '--stdin', stdin=b'').strip()


def diff(cfg, value: str, file: str, orig: str | None = None, untracked: bool = False, mode: str | None = None,
         context: int | None = None, ignore_ws: bool = False) -> dict:
    """Изменения файла: относительно последнего коммита (по умолчанию), только подготовленные (staged)
    или только неподготовленные (unstaged) — для подготовки к коммиту по частям."""
    root = repo_root(cfg, value)
    files = _rel_files(root, [file] + ([orig] if orig else []))
    opts = _diff_options(context, ignore_ws)
    if untracked:
        if file.endswith(('/', '\\')):
            return {'patch': '', 'truncated': False, 'directory': True}
        patch, truncated = _limited(root, ['diff', *opts, '--no-index', '--', '/dev/null', files[0]])
    elif mode == 'unstaged':
        patch, truncated = _limited(root, ['--literal-pathspecs', 'diff', *opts, '--', files[0]])
    else:
        base = 'HEAD' if _has_head(root) else _empty_tree(root)
        cached = ['--cached'] if mode == 'staged' else []
        patch, truncated = _limited(root, ['--literal-pathspecs', 'diff', *cached, *opts, '-M', base, '--', *reversed(files)])
    return {'patch': patch, 'truncated': truncated, 'directory': False}


def _commit_ref(root: Path, value: str) -> str:
    """Полный хеш коммита по хешу или записи stash@{N}."""
    value = (value or '').strip()
    if not (HASH.match(value) or STASH_REF.match(value)):
        raise HTTPException(404, 'Коммит не найден')
    proc = _run(root, ['rev-parse', '--verify', '--quiet', '--end-of-options', value + '^{commit}'])
    if proc.returncode:
        raise HTTPException(404, 'Коммит не найден')
    return _text(proc.stdout).strip()


def _parents(root: Path, oid: str) -> list[str]:
    return _git(root, 'rev-list', '--parents', '-n1', oid, '--').split()[1:]


def _changes(root: Path, base: str, target: str) -> list[dict]:
    """Файлы между двумя ревизиями: состояние, прежний путь и число строк."""
    names = _git(root, 'diff', '--name-status', '-z', '-M', base, target, '--').split('\0')
    stats = _git(root, 'diff', '--numstat', '-z', '-M', base, target, '--').split('\0')
    files, i = [], 0
    while i + 1 < len(names) and names[i]:
        code = names[i]
        if code[:1] in 'RC' and i + 2 < len(names):
            files.append({'status': code[0], 'orig': names[i + 1], 'path': names[i + 2]})
            i += 3
        else:
            files.append({'status': code[:1], 'orig': None, 'path': names[i + 1]})
            i += 2
    counts, j = [], 0
    while j < len(stats) and stats[j]:
        added, _, rest = stats[j].partition('\t')
        removed, _, path = rest.partition('\t')
        counts.append((added, removed))
        j += 1 if path else 3  # у переименования оба пути идут отдельными записями
    for entry, (added, removed) in zip(files, counts):
        entry['binary'] = added == '-'
        entry['added'] = int(added) if added.isdigit() else 0
        entry['removed'] = int(removed) if removed.isdigit() else 0
    return files


def commit_info(cfg, value: str, commit: str) -> dict:
    """Шапка коммита (или stash) и список изменённых файлов — без самих изменений."""
    root = repo_root(cfg, value)
    oid = _commit_ref(root, commit)
    stash_entry = bool(STASH_REF.match(commit.strip()))
    head = _git(root, 'show', '-s', '--format=%H%x1f%an%x1f%ae%x1f%at%x1f%cn%x1f%ce%x1f%ct%x1f%P%x1f%D%x1f%B', oid, '--')
    full, author, email, stamp, committer, cemail, cstamp, parents, refs, body = (head.split('\x1f', 9) + [''] * 10)[:10]
    parent_list = parents.split()
    files = _changes(root, parent_list[0] if parent_list else _empty_tree(root), oid)
    if stash_entry and len(parent_list) > 2:
        # Новые (неотслеживаемые) файлы stash лежат в третьем родителе
        for name in _git(root, 'ls-tree', '-r', '--name-only', '-z', parent_list[2]).split('\0'):
            if name:
                files.append({'status': 'A', 'orig': None, 'path': name, 'binary': False, 'added': 0, 'removed': 0,
                              'untracked': True})
    contains = [] if stash_entry else [
        line.strip() for line in _git(root, 'branch', '-a', '--format=%(refname:short)', '--contains', oid).splitlines()
        if line.strip() and not line.strip().endswith('/HEAD')][:30]
    return {'hash': full, 'author': author, 'email': email, 'date': int(stamp or 0), 'committer': committer,
            'committer_email': cemail, 'cdate': int(cstamp or 0), 'parents': parent_list,
            'refs': [r for r in refs.split(', ') if r], 'message': body.strip(),
            'files': files[:COMMIT_FILES_LIMIT], 'total': len(files), 'branches': contains}


def compare(cfg, value: str, base: str, commit: str) -> dict:
    """Файлы, которые отличаются между двумя коммитами (от base к commit)."""
    root = repo_root(cfg, value)
    old, new = _commit_ref(root, base), _commit_ref(root, commit)
    files = _changes(root, old, new)
    ahead = int(_git(root, 'rev-list', '--count', f'{old}..{new}', '--').strip() or 0)
    behind = int(_git(root, 'rev-list', '--count', f'{new}..{old}', '--').strip() or 0)
    return {'base': old, 'commit': new, 'files': files[:COMMIT_FILES_LIMIT], 'total': len(files),
            'ahead': ahead, 'behind': behind}


def commit_diff(cfg, value: str, commit: str, file: str, orig: str | None = None, untracked: bool = False,
                context: int | None = None, ignore_ws: bool = False, base: str | None = None) -> dict:
    """Изменения одного файла в коммите относительно первого родителя (или относительно base при сравнении)."""
    root = repo_root(cfg, value)
    oid = _commit_ref(root, commit)
    files = _rel_files(root, [file] + ([orig] if orig else []))
    parents = _parents(root, oid)
    if base:
        base, target = _commit_ref(root, base), oid
    elif untracked:
        if len(parents) < 3:
            raise HTTPException(404, 'В этом stash нет новых файлов')
        base, target = _empty_tree(root), parents[2]
    else:
        base, target = (parents[0] if parents else _empty_tree(root)), oid
    patch, truncated = _limited(root, ['--literal-pathspecs', 'diff', *_diff_options(context, ignore_ws), '-M',
                                       base, target, '--', *reversed(files)])
    return {'patch': patch, 'truncated': truncated}


def head_message(cfg, value: str) -> dict:
    """Сообщение последнего коммита — чтобы исправить его (amend)."""
    root = repo_root(cfg, value)
    return {'message': _git(root, 'log', '-1', '--format=%B').strip() if _has_head(root) else ''}


BLAME_LIMIT = 16 * 1024 * 1024
BLAME_LINES = 30000
ZERO = re.compile(r'^0+$')


def blame(cfg, value: str, file: str, rev: str | None = None, ignore_ws: bool = False) -> dict:
    """Кто и в каком коммите последним менял каждую строку файла (в рабочей копии или в ревизии)."""
    root = repo_root(cfg, value)
    rel = _rel_files(root, [file])[0]
    args = ['--literal-pathspecs', 'blame', '--porcelain', *(['-w'] if ignore_ws else [])]
    if rev:
        args.append(_commit_ref(root, rev))
    out, truncated = _limited(root, [*args, '--', rel], BLAME_LIMIT)
    if not out and not truncated:
        proc = _run(root, [*args, '--', rel])
        if proc.returncode:
            raise HTTPException(409, _explain(_failure(proc)))
    commits: dict[str, dict] = {}
    lines: list[dict] = []
    current = None
    for raw in out.split('\n'):
        if raw.startswith('\t'):
            if current:
                lines.append({'hash': current, 'text': raw[1:]})
                if len(lines) >= BLAME_LINES:
                    truncated = True
                    break
            continue
        head = raw.split(' ')
        if len(head) >= 3 and HASH.match(head[0]) and len(head[0]) >= 40:
            current = head[0]
            commits.setdefault(current, {'author': '', 'email': '', 'time': 0, 'summary': '', 'uncommitted': bool(ZERO.match(current))})
            continue
        if current is None:
            continue
        key, _, rest = raw.partition(' ')
        info = commits[current]
        if key == 'author':
            info['author'] = rest
        elif key == 'author-mail':
            info['email'] = rest.strip('<>')
        elif key == 'author-time':
            info['time'] = int(rest or 0)
        elif key == 'summary':
            info['summary'] = rest
    if truncated and lines and out and not out.endswith('\n'):
        lines.pop()  # последняя строка могла оборваться
    return {'file': rel, 'rev': rev, 'commits': commits, 'lines': lines, 'truncated': truncated}


REBASE_LIMIT = 300
REBASE_ACTIONS = ('pick', 'reword', 'squash', 'fixup', 'drop')


def _rebase_range(root: Path, base: str | None) -> tuple[str | None, list[str]]:
    """Коммиты от base (не включая) до HEAD, старые первыми. base=None — от самого первого коммита."""
    if not _has_head(root):
        raise HTTPException(409, 'В репозитории ещё нет коммитов')
    oid = _commit_ref(root, base) if base else None
    if oid and not _ok(root, 'merge-base', '--is-ancestor', oid, 'HEAD'):
        raise HTTPException(409, 'Выбранный коммит не входит в историю текущей ветки')
    spec = [f'{oid}..HEAD'] if oid else ['HEAD']
    if _git(root, 'rev-list', '-n1', '--merges', *spec, '--').strip():
        raise HTTPException(409, 'В диапазоне есть коммиты слияния — интерактивный rebase их не сохранит. Выберите коммит после последнего слияния.')
    hashes = _git(root, 'rev-list', '--reverse', '--topo-order', *spec, '--').split()
    if not hashes:
        raise HTTPException(409, 'После выбранного коммита в ветке ничего нет')
    if len(hashes) > REBASE_LIMIT:
        raise HTTPException(409, f'Слишком много коммитов для интерактивного rebase: {len(hashes)} (не больше {REBASE_LIMIT})')
    return oid, hashes


def rebase_plan(cfg, value: str, base: str | None = None) -> dict:
    """Коммиты для интерактивного rebase с сообщениями; отмечены уже отправленные на сервер."""
    root = repo_root(cfg, value)
    oid, hashes = _rebase_range(root, base)
    out = _git(root, 'show', '-s', '--format=%H%x1f%h%x1f%an%x1f%ae%x1f%at%x1f%B%x1e', *hashes, '--')
    found = {}
    for record in out.split('\x1e'):
        parts = record.strip('\n').split('\x1f')
        if len(parts) >= 6:
            found[parts[0]] = {'hash': parts[0], 'short': parts[1], 'author': parts[2], 'email': parts[3],
                               'date': int(parts[4] or 0), 'message': parts[5].strip()}
    pushed = set()
    if _remotes(root):
        local = set(_git(root, 'rev-list', *([f'{oid}..HEAD'] if oid else ['HEAD']), '--not', '--remotes', '--').split())
        pushed = {h for h in hashes if h not in local}
    commits = [{**found[h], 'pushed': h in pushed} for h in hashes if h in found]
    return {'base': oid, 'branch': _current_branch(root), 'commits': commits}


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


def commit(cfg, value: str, message: str, all_changes: bool = False, amend: bool = False) -> dict:
    root, git_dir = _repo(cfg, value)
    text = (message or '').replace('\r\n', '\n').strip()
    if not text:
        raise HTTPException(400, 'Напишите сообщение коммита')
    if len(text) > 20000:
        raise HTTPException(400, 'Сообщение коммита слишком длинное')
    with _exclusive(root):
        if amend and not _has_head(root):
            raise HTTPException(409, 'Исправлять нечего: в репозитории ещё нет коммитов')
        if all_changes:
            _git(root, 'add', '-A')
        _git(root, 'commit', *(['--amend'] if amend else []), '-F', '-', stdin=(text + '\n').encode('utf-8'),
             timeout=COMMIT_TIMEOUT)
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


# ---------- операции полноценного клиента ----------

PATCH_INPUT_LIMIT = 8 * 1024 * 1024


def _tag_name(root: Path, name) -> str:
    name = name.strip() if isinstance(name, str) else ''
    if not name or name.startswith('-') or len(name) > 250 or not _ok(root, 'check-ref-format', f'refs/tags/{name}'):
        raise HTTPException(400, f'Недопустимое имя тега: {name or "пусто"}')
    return name


def _remote_name(root: Path, name) -> str:
    remotes = _remotes(root)
    if not remotes:
        raise HTTPException(409, 'У репозитория нет удалённого репозитория (remote)')
    if not name:
        return 'origin' if 'origin' in remotes else remotes[0]
    if name not in remotes:
        raise HTTPException(400, f'Нет такого remote: {name}')
    return name


def _local_branch(root: Path, name) -> str:
    name = _branch_name(root, name if isinstance(name, str) else '')
    if not _ok(root, 'show-ref', '--verify', '--quiet', f'refs/heads/{name}'):
        raise HTTPException(404, f'Ветка не найдена: {name}')
    return name


def _remote_branch(root: Path, value) -> tuple[str, str]:
    """origin/feature/x → ('origin', 'feature/x'), только для существующих удалённых веток."""
    value = value.strip() if isinstance(value, str) else ''
    if not value or value.startswith('-') or not _ok(root, 'show-ref', '--verify', '--quiet', f'refs/remotes/{value}'):
        raise HTTPException(400, f'Удалённая ветка не найдена: {value or "пусто"}')
    owner = next((r for r in sorted(_remotes(root), key=len, reverse=True) if value.startswith(r + '/')), None)
    if not owner:
        raise HTTPException(400, f'Удалённая ветка не найдена: {value}')
    return owner, value[len(owner) + 1:]


def _upstream(root: Path, branch: str) -> tuple[str, str] | None:
    """Remote и ветка на нём, с которой связана локальная ветка."""
    out = _git(root, 'for-each-ref', '--format=%(upstream:remotename)%00%(upstream:remoteref)', f'refs/heads/{branch}').strip()
    remote, _, ref = out.partition('\0')
    return (remote, ref) if remote and ref else None


def _current_branch(root: Path) -> str | None:
    proc = _run(root, ['symbolic-ref', '--quiet', '--short', 'HEAD'])
    return (_text(proc.stdout).strip() or None) if proc.returncode == 0 else None


def _flag(args: dict, key: str) -> bool:
    return args.get(key) is True


def _attempt(root: Path, git_dir: Path, args: list[str], *, timeout: float = LOCAL_TIMEOUT) -> dict:
    """Операция, которая может остановиться на конфликте: это не ошибка, а новое состояние репозитория."""
    before = _operation(git_dir)
    proc = _run(root, args, timeout=timeout)
    if proc.returncode:
        status = _status(root, git_dir)
        if any(f['conflict'] for f in status['files']) or (status['operation'] and not before):
            return {'status': status, 'conflict': True, 'output': _failure(proc)}
        raise HTTPException(409, _explain(_failure(proc)))
    output = (_text(proc.stdout) + '\n' + _text(proc.stderr)).strip()
    return {'status': _status(root, git_dir), 'output': output[-2000:]}


def _done(root: Path, git_dir: Path, output: str = '') -> dict:
    return {'status': _status(root, git_dir), 'output': output.strip()[-2000:]}


def _fetch(root, git_dir, a):
    if a.get('remote'):
        out = _git(root, 'fetch', '--prune', '--tags', _remote_name(root, a.get('remote')), timeout=NETWORK_TIMEOUT)
    else:
        _remote_name(root, None)
        out = _git(root, 'fetch', '--all', '--prune', '--tags', timeout=NETWORK_TIMEOUT)
    return _done(root, git_dir, out)


def _pull(root, git_dir, a):
    flags = {'ff-only': ['--ff-only'], 'merge': ['--no-rebase', '--no-edit'], 'rebase': ['--rebase']}.get(a.get('mode') or 'ff-only')
    if flags is None:
        raise HTTPException(400, 'Неизвестный режим pull')
    branch = _current_branch(root)
    if not branch or not _upstream(root, branch):
        raise HTTPException(409, 'У текущей ветки нет связанной удалённой ветки')
    extra = ['--autostash'] if _flag(a, 'autostash') else []
    return _attempt(root, git_dir, ['pull', *flags, *extra], timeout=NETWORK_TIMEOUT)


def _push(root, git_dir, a):
    branch = _local_branch(root, a['branch']) if a.get('branch') else _current_branch(root)
    if not branch:
        raise HTTPException(409, 'HEAD не на ветке — отправлять нечего')
    flags = (['--force-with-lease'] if _flag(a, 'force') else []) + (['--follow-tags'] if _flag(a, 'tags') else [])
    upstream = _upstream(root, branch)
    if upstream and not a.get('remote'):
        remote, ref = upstream
        out = _git(root, 'push', *flags, remote, f'refs/heads/{branch}:{ref}', timeout=NETWORK_TIMEOUT)
    else:
        remote = _remote_name(root, a.get('remote'))
        out = _git(root, 'push', *flags, '-u', remote, f'refs/heads/{branch}:refs/heads/{branch}', timeout=NETWORK_TIMEOUT)
    return _done(root, git_dir, out)


def _branch_create(root, git_dir, a):
    name = _branch_name(root, a.get('name') if isinstance(a.get('name'), str) else '')
    start = [_revision(root, a['start'])] if a.get('start') else []
    if _flag(a, 'checkout'):
        _git(root, 'switch', '-c', name, *start)
    else:
        _git(root, 'branch', name, *start)
    return _done(root, git_dir)


def _branch_rename(root, git_dir, a):
    old = _local_branch(root, a.get('branch'))
    _git(root, 'branch', '-m', old, _branch_name(root, a.get('name') if isinstance(a.get('name'), str) else ''))
    return _done(root, git_dir)


def _branch_delete_remote(root, git_dir, a):
    remote, name = _remote_branch(root, a.get('ref'))
    out = _git(root, 'push', remote, '--delete', f'refs/heads/{name}', timeout=NETWORK_TIMEOUT)
    return _done(root, git_dir, out)


def _branch_upstream(root, git_dir, a):
    branch = _local_branch(root, a.get('branch'))
    if a.get('upstream'):
        remote, name = _remote_branch(root, a.get('upstream'))
        _git(root, 'branch', f'--set-upstream-to={remote}/{name}', branch)
    else:
        _git(root, 'branch', '--unset-upstream', branch)
    return _done(root, git_dir)


def _branch_ff(root, git_dir, a):
    """Перемотать ветку (не текущую) до её удалённой — без переключения."""
    branch = _local_branch(root, a.get('branch'))
    if branch == _current_branch(root):
        raise HTTPException(409, 'Это текущая ветка — обновите её через Pull')
    if not _upstream(root, branch):
        raise HTTPException(409, 'У ветки нет связанной удалённой ветки')
    tracking = _git(root, 'rev-parse', '--symbolic-full-name', f'{branch}@{{upstream}}').strip()
    if not tracking.startswith('refs/'):
        raise HTTPException(409, 'Не удалось определить удалённую ветку')
    _git(root, 'fetch', '.', f'{tracking}:refs/heads/{branch}')
    return _done(root, git_dir)


def _checkout_detach(root, git_dir, a):
    _git(root, 'switch', '--detach', _revision(root, a.get('commit')))
    return _done(root, git_dir)


def _merge(root, git_dir, a):
    target = _revision(root, a.get('ref'))
    flags = {'ff': [], 'no-ff': ['--no-ff'], 'ff-only': ['--ff-only'], 'squash': ['--squash']}.get(a.get('mode') or 'ff')
    if flags is None:
        raise HTTPException(400, 'Неизвестный режим слияния')
    return _attempt(root, git_dir, ['merge', *flags, '--no-edit', '--end-of-options', target])


def _rebase(root, git_dir, a):
    return _attempt(root, git_dir, ['rebase', '--end-of-options', _revision(root, a.get('onto'))])


def _rebase_interactive(root, git_dir, a):
    """Интерактивный rebase по плану из интерфейса: порядок, pick/reword/squash/fixup/drop, новые сообщения.

    Список git (todo) подставляется вместо редактора; новое сообщение задаётся строкой exec после коммита
    (или после группы squash/fixup), поэтому переживает остановку на конфликте и «Продолжить».
    """
    if _operation(git_dir):
        raise HTTPException(409, 'Сначала завершите или отмените текущую операцию')
    oid, hashes = _rebase_range(root, a.get('base') or None)
    todo = a.get('todo')
    if not isinstance(todo, list) or not todo:
        raise HTTPException(400, 'Пустой план rebase')
    steps = []
    for item in todo:
        if not isinstance(item, dict) or item.get('action') not in REBASE_ACTIONS or not isinstance(item.get('hash'), str):
            raise HTTPException(400, 'Недопустимый шаг плана')
        message = item.get('message')
        steps.append({'hash': item['hash'], 'action': item['action'],
                      'message': message.replace('\r\n', '\n').strip() if isinstance(message, str) else ''})
    if sorted(s['hash'] for s in steps) != sorted(hashes):
        raise HTTPException(409, 'Ветка изменилась, пока открыт план. Откройте rebase заново.')
    kept = [s for s in steps if s['action'] != 'drop']
    if not kept:
        raise HTTPException(400, 'Нельзя выбросить все коммиты — для этого есть «Сбросить ветку»')
    if kept[0]['action'] in ('squash', 'fixup'):
        raise HTTPException(400, 'Первый коммит не с чем объединить: squash и fixup склеивают с предыдущим')
    if any(s['action'] == 'reword' and not s['message'] for s in steps):
        raise HTTPException(400, 'У коммита для reword пустое сообщение')

    work = git_dir / 'webapp-rebase'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    posix = lambda p: str(p).replace('\\', '/')  # noqa: E731 — пути для sh из Git
    if "'" in posix(work):
        raise HTTPException(409, 'Путь к репозиторию содержит апостроф — интерактивный rebase недоступен')
    lines, pending = [], None
    for i, step in enumerate(steps):
        if step['action'] in ('pick', 'reword', 'drop') and pending:
            lines.append(pending)
            pending = None
        lines.append(f"{'pick' if step['action'] == 'reword' else step['action']} {step['hash']}")
        if step['action'] == 'reword':
            message_file = work / f'message-{i}.txt'
            message_file.write_text(step['message'] + '\n', encoding='utf-8', newline='\n')
            pending = f"exec git commit --amend --quiet --no-verify --allow-empty -F '{posix(message_file)}'"
    if pending:
        lines.append(pending)
    plan = work / 'todo.txt'
    plan.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')
    # Свой stash вместо --autostash: git возвращает изменения без индекса, а подготовленное должно остаться подготовленным
    stashed = False
    if _flag(a, 'autostash') and _parse_status(_git(root, 'status', '--porcelain=v2', '-z', '--untracked-files=no'))['files']:
        _git(root, 'stash', 'push', '-m', 'WebApp: перед интерактивным rebase')
        stashed = True
    proc = _run(root, ['rebase', '-i', *([oid] if oid else ['--root'])], timeout=COMMIT_TIMEOUT,
                env={'GIT_SEQUENCE_EDITOR': 'cp "$WEBAPP_REBASE_TODO"', 'WEBAPP_REBASE_TODO': posix(plan)})
    status = _status(root, git_dir)
    note = ''
    if stashed:
        if status['operation']:
            note = 'Незакоммиченные изменения спрятаны в stash «WebApp: перед интерактивным rebase» — верните их после завершения rebase.'
        else:
            restore = _run(root, ['stash', 'pop', '--index'])
            if restore.returncode:
                restore = _run(root, ['stash', 'pop'])
            if restore.returncode:
                note = 'Не удалось вернуть изменения из stash: ' + _failure(restore)
            status = _status(root, git_dir)
    if proc.returncode:
        if any(f['conflict'] for f in status['files']) or status['operation']:
            return {'status': status, 'conflict': True, 'output': '\n\n'.join(filter(None, [_failure(proc), note]))}
        raise HTTPException(409, _explain('\n\n'.join(filter(None, [_failure(proc), note]))))
    if not status['operation']:
        shutil.rmtree(work, ignore_errors=True)
    return {'status': status, 'output': note}


def _pick(kind: str):
    def run(root, git_dir, a):
        oid = _commit_ref(root, a.get('commit'))
        mainline = ['-m', '1'] if len(_parents(root, oid)) > 1 else []
        extra = ['--no-edit'] if kind == 'revert' else []
        return _attempt(root, git_dir, [kind, *extra, *mainline, oid])
    return run


def _reset(root, git_dir, a):
    mode = a.get('mode') or 'mixed'
    if mode not in ('soft', 'mixed', 'hard'):
        raise HTTPException(400, 'Неизвестный режим reset')
    _git(root, 'reset', '-q', f'--{mode}', _commit_ref(root, a.get('commit')), '--')
    return _done(root, git_dir)


def _tag_create(root, git_dir, a):
    name = _tag_name(root, a.get('name'))
    target = _commit_ref(root, a.get('commit')) if a.get('commit') else 'HEAD'
    message = a.get('message').strip() if isinstance(a.get('message'), str) else ''
    if message:
        _git(root, 'tag', '-a', '-F', '-', name, target, stdin=(message[:20000] + '\n').encode('utf-8'))
    else:
        _git(root, 'tag', name, target)
    return _done(root, git_dir)


def _tag_delete(root, git_dir, a):
    _git(root, 'tag', '-d', _tag_name(root, a.get('name')))
    return _done(root, git_dir)


def _tag_push(root, git_dir, a):
    name = _tag_name(root, a.get('name'))
    out = _git(root, 'push', _remote_name(root, a.get('remote')), f'refs/tags/{name}', timeout=NETWORK_TIMEOUT)
    return _done(root, git_dir, out)


def _tag_delete_remote(root, git_dir, a):
    name = _tag_name(root, a.get('name'))
    out = _git(root, 'push', _remote_name(root, a.get('remote')), '--delete', f'refs/tags/{name}', timeout=NETWORK_TIMEOUT)
    return _done(root, git_dir, out)


def _operation_step(step: str):
    def run(root, git_dir, a):
        op = _operation(git_dir)
        if not op:
            raise HTTPException(409, 'Сейчас не идёт ни слияние, ни rebase, ни cherry-pick')
        if step == 'skip' and op == 'merge':
            raise HTTPException(400, 'Слияние нельзя пропустить — только завершить или отменить')
        if step == 'abort':
            _git(root, op, '--abort')
            return _done(root, git_dir)
        return _attempt(root, git_dir, [op, f'--{step}'])
    return run


def _apply(root, git_dir, a):
    """Подготовить, убрать или отменить отдельные блоки и строки: патч собирает интерфейс."""
    patch = a.get('patch')
    if not isinstance(patch, str) or not patch.startswith('diff --git ') or len(patch) > PATCH_INPUT_LIMIT:
        raise HTTPException(400, 'Недопустимый патч')
    args = ['apply', '--recount', '--whitespace=nowarn']
    if _flag(a, 'cached'):
        args.append('--cached')
    if _flag(a, 'reverse'):
        args.append('--reverse')
    _git(root, *args, '-', stdin=patch.replace('\r\n', '\n').encode('utf-8'))
    return _done(root, git_dir)


def _discard(root, git_dir, a):
    """Отменить изменения файлов: неподготовленные — до индекса, с флагом staged — до последнего коммита."""
    paths = _rel_files(root, a.get('files') or [])
    if not paths:
        raise HTTPException(400, 'Не выбраны файлы')
    out = _git(root, 'status', '--porcelain=v2', '-z', '--untracked-files=normal')
    state = {f['path']: f for f in _parse_status(out)['files']}
    untracked = [p for p in paths if state.get(p, {}).get('untracked')]
    tracked = [p for p in paths if p not in untracked]
    if any(state.get(p, {}).get('conflict') for p in tracked):
        raise HTTPException(409, 'У файла конфликт: выберите нашу или их версию')
    if tracked and _flag(a, 'staged'):
        if not _has_head(root):
            raise HTTPException(409, 'В репозитории ещё нет коммитов — отменять не к чему')
        known = set(_git(root, '--literal-pathspecs', 'ls-tree', '-r', '--name-only', '-z', 'HEAD', '--', *tracked).split('\0'))
        old = [p for p in tracked if p in known]
        added = [p for p in tracked if p not in known]
        if old:
            _git(root, '--literal-pathspecs', 'restore', '--source=HEAD', '--staged', '--worktree', '--', *old)
        if added:  # новый подготовленный файл: убрать из индекса и удалить
            _git(root, '--literal-pathspecs', 'rm', '-f', '-q', '--', *added)
    elif tracked:
        _git(root, '--literal-pathspecs', 'restore', '--worktree', '--', *tracked)
    if untracked:
        _git(root, '--literal-pathspecs', 'clean', '-f', '-d', '-q', '--', *untracked)
    return _done(root, git_dir)


def _resolve(root, git_dir, a):
    side = a.get('side')
    if side not in ('ours', 'theirs'):
        raise HTTPException(400, 'Выберите нашу или их версию')
    paths = _rel_files(root, a.get('files') or [])
    if not paths:
        raise HTTPException(400, 'Не выбраны файлы')
    _git(root, '--literal-pathspecs', 'checkout', f'--{side}', '--', *paths)
    _git(root, '--literal-pathspecs', 'add', '--', *paths)
    return _done(root, git_dir)


def _ignore(root, git_dir, a):
    pattern = a.get('pattern').strip() if isinstance(a.get('pattern'), str) else ''
    if not pattern or len(pattern) > 500 or any(ch in pattern for ch in '\r\n\0'):
        raise HTTPException(400, 'Недопустимый шаблон')
    target = root / '.gitignore'
    try:
        text = target.read_text('utf-8') if target.exists() else ''
        if pattern not in (line.strip() for line in text.splitlines()):
            with open(target, 'a', encoding='utf-8', newline='\n') as fh:
                fh.write(('' if not text or text.endswith('\n') else '\n') + pattern + '\n')
    except (OSError, UnicodeDecodeError) as e:
        raise HTTPException(409, f'Не удалось изменить .gitignore: {e}') from None
    return _done(root, git_dir)


def _remote_add(root, git_dir, a):
    name, url = a.get('name'), a.get('url')
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9._][A-Za-z0-9._-]{0,99}', name):
        raise HTTPException(400, 'Недопустимое имя remote')
    if not isinstance(url, str) or not url.strip() or url.strip().startswith('-') or len(url) > 2000:
        raise HTTPException(400, 'Недопустимый адрес remote')
    _git(root, 'remote', 'add', '--', name, url.strip())
    return _done(root, git_dir)


def _remote_remove(root, git_dir, a):
    name = a.get('name')
    if name not in _remotes(root):
        raise HTTPException(400, f'Нет такого remote: {name}')
    _git(root, 'remote', 'remove', name)
    return _done(root, git_dir)


def _stash_save(root, git_dir, a):
    message = a.get('message').strip()[:500] if isinstance(a.get('message'), str) else ''
    args = ['stash', 'push']
    if _flag(a, 'staged'):
        args.append('--staged')
    else:
        if a.get('untracked', True) is not False:
            args.append('--include-untracked')
        if _flag(a, 'keep_index'):
            args.append('--keep-index')
    _git(root, *args, *(['-m', message] if message else []))
    return _done(root, git_dir)


def _worktree_add(root, git_dir, a):
    """Новая рабочая копия рядом с репозиторием: папка <имя> в той же родительской папке."""
    name = a.get('name').strip() if isinstance(a.get('name'), str) else ''
    if not re.fullmatch(r'[^\\/:*?"<>|\0]{1,120}', name) or name in ('.', '..') or name.startswith('-'):
        raise HTTPException(400, 'Недопустимое имя папки')
    target = (root.parent / name).resolve()
    if target.parent != root.parent.resolve() or not a['_cfg'].path_allowed(str(target)):
        raise HTTPException(403, 'Папка вне разрешённых')
    if target.exists():
        raise HTTPException(409, f'Папка уже существует: {target}')
    branch = a.get('branch') if isinstance(a.get('branch'), str) else ''
    if _flag(a, 'create'):
        start = [_revision(root, a['start'])] if a.get('start') else []
        _git(root, 'worktree', 'add', '-b', _branch_name(root, branch), str(target), *start)
    else:
        _git(root, 'worktree', 'add', str(target), _local_branch(root, branch))
    return {**_done(root, git_dir), 'path': str(target)}


def _worktree_remove(root, git_dir, a):
    path = a.get('path') if isinstance(a.get('path'), str) else ''
    known = {os.path.normcase(w['path']): w for w in _worktrees(a['_cfg'], root)}
    entry = known.get(os.path.normcase(str(Path(path).resolve()))) if path else None
    if not entry or entry['current'] or entry['bare']:
        raise HTTPException(400, 'Эту рабочую копию удалить нельзя')
    _git(root, 'worktree', 'remove', *(['--force'] if _flag(a, 'force') else []), entry['path'])
    _git(root, 'worktree', 'prune')
    return _done(root, git_dir)


def _submodule_update(root, git_dir, a):
    paths = _rel_files(root, [a['path']]) if a.get('path') else []
    out = _git(root, 'submodule', 'update', '--init', '--recursive', '--', *paths, timeout=NETWORK_TIMEOUT)
    return _done(root, git_dir, out)


ACTIONS = {
    'worktree.add': _worktree_add, 'worktree.remove': _worktree_remove, 'submodule.update': _submodule_update,
    'fetch': _fetch, 'pull': _pull, 'push': _push,
    'branch.create': _branch_create, 'branch.rename': _branch_rename, 'branch.delete_remote': _branch_delete_remote,
    'branch.upstream': _branch_upstream, 'branch.ff': _branch_ff, 'checkout.detach': _checkout_detach,
    'merge': _merge, 'rebase': _rebase, 'rebase.interactive': _rebase_interactive, 'cherry-pick': _pick('cherry-pick'), 'revert': _pick('revert'), 'reset': _reset,
    'tag.create': _tag_create, 'tag.delete': _tag_delete, 'tag.push': _tag_push, 'tag.delete_remote': _tag_delete_remote,
    'op.continue': _operation_step('continue'), 'op.abort': _operation_step('abort'), 'op.skip': _operation_step('skip'),
    'apply': _apply, 'discard': _discard, 'resolve': _resolve, 'ignore': _ignore,
    'remote.add': _remote_add, 'remote.remove': _remote_remove, 'stash.save': _stash_save,
}


def action(cfg, value: str, name: str, args: dict | None = None) -> dict:
    """Операции полноценного клиента: одна за раз на репозиторий, в ответе — свежий статус."""
    handler = ACTIONS.get(name)
    if not handler:
        raise HTTPException(400, 'Неизвестная операция')
    root, git_dir = _repo(cfg, value)
    with _exclusive(root):
        # _cfg — для проверки разрешённых папок (worktree); из запроса это поле не принимается
        return handler(root, git_dir, {**(args if isinstance(args, dict) else {}), '_cfg': cfg})
