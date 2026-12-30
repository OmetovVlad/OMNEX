"""Bounded filesystem access for the authenticated WebApp."""
from __future__ import annotations

import codecs
import os
import shutil
import stat
import string
import sys
from pathlib import Path

import psutil

from app.core import exceptions as errors
from app.core.config import norm_path

PREVIEW_LIMIT = 256 * 1024
IMAGE_LIMIT = 20 * 1024 * 1024
IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp'}
TEXT_EXTENSIONS = {'.txt', '.md', '.json', '.yaml', '.yml', '.toml', '.ini', '.log', '.csv', '.tsv',
    '.py', '.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.html', '.htm', '.css', '.scss', '.xml',
    '.svg', '.sh', '.ps1', '.bat', '.cmd', '.sql', '.conf', '.cfg', '.env', '.ovpn', '.rs', '.go',
    '.java', '.c', '.cpp', '.h', '.cs', '.rb', '.php', '.vue', '.svelte', '.properties', '.gitignore'}


def _is_root_ancestor(cfg, path: Path) -> bool:
    """Папка не разрешена сама, но содержит разрешённые PROJECT_ROOTS — нужна как путь к ним
    (например, /home/user над /home/user/Projects). Показывать её содержимое можно только
    цепочкой к разрешённым папкам, без соседних файлов и чужих каталогов."""
    roots = cfg.project_roots
    if '*' in roots:
        return False
    p = Path(norm_path(str(path)))
    return any(Path(norm_path(root)).is_relative_to(p) and Path(norm_path(root)) != p for root in roots)


def _browsable(cfg, path: Path) -> bool:
    return cfg.path_allowed(str(path)) or _is_root_ancestor(cfg, path)


def checked_path(cfg, value: str, *, ancestors: bool = False) -> Path:
    try:
        path = Path(os.path.expandvars(value)).expanduser().resolve()
        if not cfg.path_allowed(str(path)) and not (ancestors and _is_root_ancestor(cfg, path)):
            raise errors.AccessDenied('Путь недоступен')
        info = path.stat()
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise errors.InvalidInput('Этот тип файла не поддерживается')
        return path
    except (FileNotFoundError, NotADirectoryError):
        raise errors.NotFound('Файл или папка не найдены') from None
    except PermissionError:
        raise errors.AccessDenied('Нет доступа к файлу или папке') from None
    except (OSError, ValueError, RuntimeError):
        raise errors.InvalidInput('Не удалось открыть указанный путь') from None


def _drive_paths() -> list[Path]:
    if os.name == 'nt':
        return [Path(f'{letter}:\\') for letter in string.ascii_uppercase]

    root = Path('/')
    try:
        partitions = psutil.disk_partitions()
        root_device = next((p.device for p in partitions if p.mountpoint == '/'), None)
        paths = {root: None}
        for partition in partitions:
            path = Path(partition.mountpoint)
            if partition.device == root_device:
                continue  # повторное подключение корневого тома
            if sys.platform == 'darwin' and path.is_relative_to('/System/Volumes'):
                continue  # служебные тома macOS
            paths[path] = None
        if sys.platform.startswith('linux'):
            for partition in psutil.disk_partitions(all=True):
                path = Path(partition.mountpoint)
                if partition.fstype in ('9p', 'drvfs', 'cifs', 'smb3', 'nfs', 'nfs4', 'fuse.sshfs') and any(
                    path.is_relative_to(parent) for parent in ('/mnt', '/media', '/run/media')
                ):
                    paths[path] = None
        return list(paths)
    except OSError:
        return [root]


def roots(cfg) -> dict:
    drives = []
    for root in _drive_paths():
        if cfg.path_allowed(str(root)) and root.is_dir():
            try:
                total, _, free = shutil.disk_usage(root)
            except OSError:
                total = free = 0
            drives.append({'path': str(root), 'name': root.drive or root.name or str(root), 'total': total, 'free': free})
    home = Path.home()
    folders = {'Desktop': home / 'Desktop', 'Personal': home / 'Documents',
               '{374DE290-123F-4565-9164-39C4925E467B}': home / 'Downloads'}
    if os.name == 'nt':
        # Windows may move these folders to OneDrive or another disk.
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as key:
                for name in folders:
                    try:
                        folders[name] = Path(os.path.expandvars(winreg.QueryValueEx(key, name)[0]))
                    except OSError:
                        pass
        except OSError:
            pass
    places = [('Рабочий стол', folders['Desktop']), ('Загрузки', folders['{374DE290-123F-4565-9164-39C4925E467B}']),
              ('Документы', folders['Personal']), ('Домашняя папка', home)]
    places += [(Path(r).name or r, Path(r)) for r in cfg.project_roots if r != '*']
    seen, result = set(), []
    for name, path in places:
        if path.is_dir() and cfg.path_allowed(str(path)):
            key = os.path.normcase(str(path.resolve()))
            if key not in seen:
                seen.add(key)
                result.append({'name': name, 'path': str(path.resolve())})
    return {'drives': drives, 'places': result}


def listing(cfg, value: str, hidden: bool = False) -> dict:
    path = checked_path(cfg, value, ancestors=True)
    if not path.is_dir():
        raise errors.InvalidInput('Указанный путь — файл. Выберите его родительскую папку.')
    entries, skipped = [], 0
    try:
        with os.scandir(path) as iterator:
            for entry in iterator:
                try:
                    if not _browsable(cfg, Path(entry.path)):
                        continue
                    info = entry.stat()
                    if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                        continue
                    attrs = getattr(info, 'st_file_attributes', 0)
                    is_hidden = entry.name.startswith('.') or bool(attrs & 0x6)
                    if is_hidden and not hidden:
                        skipped += 1
                        continue
                    is_dir = stat.S_ISDIR(info.st_mode)
                    entries.append({'name': entry.name, 'path': entry.path, 'dir': is_dir,
                        'size': 0 if is_dir else info.st_size, 'mtime': info.st_mtime, 'hidden': is_hidden})
                except (OSError, ValueError):
                    continue
    except PermissionError:
        raise errors.AccessDenied('Нет доступа к папке') from None
    except OSError:
        raise errors.InvalidInput('Не удалось прочитать папку') from None
    entries.sort(key=lambda item: (not item['dir'], item['name'].lower()))
    parent = str(path.parent) if path.parent != path and _browsable(cfg, path.parent) else None
    return {'path': str(path), 'parent': parent, 'allowed': cfg.path_allowed(str(path)),
            'entries': entries[:3000], 'truncated': len(entries) > 3000,
            'hidden_count': skipped, 'total': len(entries)}


def resolve(cfg, value: str) -> dict:
    path = checked_path(cfg, value, ancestors=True)
    if path.is_file() and not cfg.path_allowed(str(path.parent)):
        raise errors.AccessDenied('Родительская папка недоступна')
    return {'path': str(path), 'dir': path.is_dir(), 'parent': str(path.parent)}


def preview(cfg, value: str) -> dict:
    path = checked_path(cfg, value)
    if not path.is_file():
        raise errors.InvalidInput('Выберите файл для предпросмотра')
    size = path.stat().st_size
    if path.suffix.lower() in IMAGE_EXTENSIONS:
        if size > IMAGE_LIMIT:
            return {'kind': 'unsupported', 'reason': 'Изображение больше 20 МБ. Скачайте его для просмотра.'}
        return {'kind': 'image', 'size': size}
    try:
        with path.open('rb') as stream:
            raw = stream.read(PREVIEW_LIMIT + 1)
    except PermissionError:
        raise errors.AccessDenied('Нет доступа к файлу') from None
    except OSError:
        raise errors.InvalidInput('Не удалось прочитать файл') from None
    truncated, raw = len(raw) > PREVIEW_LIMIT, raw[:PREVIEW_LIMIT]
    encoding = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    if encoding != 'utf-16' and b'\x00' in raw:
        return {'kind': 'unsupported'}
    try:
        content = codecs.getincrementaldecoder(encoding)().decode(raw, final=not truncated)
    except UnicodeError:
        if path.suffix.lower() not in TEXT_EXTENSIONS:
            return {'kind': 'unsupported'}
        encoding = 'windows-1251'
        content = raw.decode('cp1251', errors='replace')
    if any(ord(char) < 32 and char not in '\t\r\n\f' for char in content):
        return {'kind': 'unsupported'}
    return {'kind': 'text', 'size': size, 'content': content, 'truncated': truncated,
            'encoding': 'UTF-8' if encoding == 'utf-8-sig' else encoding.upper()}


def mkdir(cfg, path: str, name: str) -> dict[str, str]:
    name = name.strip()
    if (
        not name
        or any(ch in name for ch in '<>:"/\\|?*')
        or any(ord(ch) < 32 for ch in name)
        or name.endswith((".", " "))
        or name.split(".")[0].upper()
        in {
            "CON",
            "PRN",
            "AUX",
            "NUL",
            *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10)),
        }
    ):
        raise errors.InvalidInput("Недопустимое имя папки")
    parent = checked_path(cfg, path)
    target = parent / name
    if not cfg.path_allowed(str(target)):
        raise errors.AccessDenied("Папка недоступна")
    try:
        target.mkdir(parents=False, exist_ok=False)
    except FileExistsError:
        raise errors.Conflict("Такая папка уже есть") from None
    except OSError as e:
        raise errors.InvalidInput(f"Не удалось создать папку: {e.strerror or e}") from None
    return {"path": str(target)}
