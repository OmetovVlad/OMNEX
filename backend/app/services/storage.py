"""Перенос истории чатов CLI в другую папку (например, с заполненного диска C на D).

Папки истории (~/.claude/projects, ~/.codex/sessions и др.) копируются в <папка>/<движок>/<имя>,
а на старом месте остаётся ссылка (junction в Windows, symlink в других ОС). Поэтому WebApp,
Claude Desktop, Codex и CLI в терминале продолжают работать по прежним путям.

Порядок: копирование без остановки работы → короткая пауза CLI и подмена папок на ссылки →
докопирование того, что успело измениться → удаление старой копии после сверки.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import time
from pathlib import Path

from app.accounts import SYSTEM_DIR
from app.infrastructure.json_storage import read_json, save_json

log = logging.getLogger(__name__)

ITEMS = (("claude", "projects"), ("claude", "file-history"),
         ("codex", "sessions"), ("codex", "archived_sessions"), ("codex", "generated_images"))
LABELS = {"projects": "История чатов Claude", "file-history": "Снимки файлов Claude",
          "sessions": "История чатов Codex", "archived_sessions": "Архив чатов Codex",
          "generated_images": "Картинки Codex"}
RESERVE = 200 * 1024 ** 2  # оставить свободным на целевом диске
WAIT_IDLE = 30 * 60  # сколько ждать окончания ответов агентов перед подменой


class StorageError(Exception):
    pass


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _real(path: Path) -> Path:
    return Path(os.path.realpath(path))


def _same(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _inside(path: Path, base: Path) -> bool:
    p, b = os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.normpath(base))
    return p == b or p.startswith(b.rstrip("\\/") + os.sep)


def _make_link(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _remove_link(link: Path) -> None:
    if link.is_junction():
        link.rmdir()
    else:
        link.unlink()


def _files(root: Path):
    """Файлы папки (относительный путь, stat); вложенные ссылки не обходим."""
    if not root.is_dir():
        return
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not _is_link(Path(base) / d)]
        for name in names:
            path = Path(base) / name
            try:
                yield path.relative_to(root), path.stat()
            except OSError:
                continue  # файл удалили во время обхода


def tree_size(root: Path) -> int:
    return sum(st.st_size for _, st in _files(root))


def _stale(st: os.stat_result, dest: Path) -> bool:
    try:
        cur = dest.stat()
    except FileNotFoundError:
        return True
    return st.st_mtime_ns > cur.st_mtime_ns or (st.st_mtime_ns == cur.st_mtime_ns and st.st_size != cur.st_size)


def copy_tree(src: Path, dst: Path, progress=None) -> list[str]:
    """Копирует новые и изменившиеся файлы. Более свежие файлы в dst не трогает. Возвращает ошибки."""
    errors = []
    dst.mkdir(parents=True, exist_ok=True)
    for rel, st in _files(src):
        out = dst / rel
        try:
            if _stale(st, out):
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src / rel, out)
        except OSError as e:
            errors.append(f"{src / rel}: {e.strerror or e}")
        if progress:
            progress(st.st_size)
    return errors


def missing_in(src: Path, dst: Path) -> list[str]:
    """Файлы src, которых нет в dst или которые там меньше (сверка перед удалением старой копии)."""
    bad = []
    for rel, st in _files(src):
        try:
            if (dst / rel).stat().st_size < st.st_size:
                bad.append(str(rel))
        except OSError:
            bad.append(str(rel))
    return bad


def _drive_ok(path: Path) -> bool:
    if os.name != "nt":
        return True
    drive = os.path.splitdrive(str(path))[0]
    return bool(re.fullmatch(r"[A-Za-z]:", drive)) and Path(drive + "\\").exists()


class Storage:
    def __init__(self, mgr, data_dir: Path):
        self.mgr = mgr
        self.path = data_dir / "storage.json"
        self.job: dict | None = None
        self.task: asyncio.Task | None = None

    # --- состояние ---
    def items(self) -> list[dict]:
        out = []
        for engine, name in ITEMS:
            link = SYSTEM_DIR[engine] / name
            if not link.parent.is_dir():
                continue  # CLI не установлен
            linked = _is_link(link)
            real = _real(link) if linked else link
            out.append({"engine": engine, "name": name, "label": LABELS[name], "path": str(link),
                        "real": str(real), "linked": linked, "exists": real.is_dir()})
        return out

    def root(self) -> str | None:
        return (read_json(self.path, {}) or {}).get("root")

    def info(self) -> dict:
        items = self.items()
        for item in items:
            item["size"] = tree_size(Path(item["real"]))
        drives = {}
        for item in items:
            anchor = Path(item["real"]).anchor or "/"
            if anchor not in drives:
                try:
                    usage = shutil.disk_usage(anchor)
                    drives[anchor] = {"free": usage.free, "total": usage.total}
                except OSError:
                    pass
        default = str(Path(os.path.splitdrive(os.path.abspath(self.path))[0] + os.sep) / "OmnexChats") if os.name == "nt" \
            else str(Path.home() / "OmnexChats")
        return {"root": self.root(), "suggested": default, "items": items, "drives": drives, "job": self.job}

    # --- перенос ---
    def _plan(self, root: str | None) -> list[dict]:
        if root:
            base = Path(os.path.expandvars(root.strip())).expanduser()
            if not base.is_absolute():
                raise StorageError("Укажите полный путь к папке, например D:\\OmnexChats")
            if not _drive_ok(base):
                raise StorageError("Нужна папка на локальном диске этого ПК (сетевые пути не поддерживаются)")
            if base.exists() and not base.is_dir():
                raise StorageError("По этому пути находится файл, а не папка")
            base = Path(os.path.abspath(base))
        else:
            base = None
        plan = []
        saved = self.root()
        for item in self.items():
            link, real = Path(item["path"]), Path(item["real"])
            if item["linked"] and not (saved and _inside(real, Path(saved))):
                # Чужую ссылку не трогаем: после переноса старую папку удаляем, а на неё могут ссылаться другие.
                raise StorageError(f"{link} уже ссылается на {real}, и эту ссылку создал не перенос OMNEX. "
                                   "Перенесите эту папку вручную.")
            dst = base / item["engine"] / item["name"] if base else link
            if base:
                for other in self.items():
                    for p in {Path(other["path"]), Path(other["real"])}:
                        if _inside(dst, p) or _inside(p, dst):
                            if not (_same(p, dst) and _same(dst, real)):
                                raise StorageError(f"Новая папка не может находиться внутри папки истории или содержать её: {p}")
            if _same(real, dst):
                continue
            if base and dst.exists() and _is_link(dst):
                raise StorageError(f"{dst} — ссылка. Выберите другую папку.")
            plan.append({**item, "dst": str(dst)})
        if base:
            on_other_drive = sum(tree_size(Path(p["real"])) for p in plan
                                 if os.path.splitdrive(p["real"])[0].lower() != os.path.splitdrive(str(base))[0].lower())
            probe = base
            while not probe.exists():
                probe = probe.parent
            if shutil.disk_usage(probe).free < on_other_drive + RESERVE:
                raise StorageError(f"На целевом диске мало места: нужно около {on_other_drive / 1024 ** 3:.1f} ГБ")
        return plan

    async def start(self, root: str | None) -> dict:
        if self.task and not self.task.done():
            raise StorageError("Перенос уже идёт")
        plan = await asyncio.to_thread(self._plan, root)
        if self.task and not self.task.done():
            raise StorageError("Перенос уже идёт")
        root = str(Path(os.path.abspath(Path(os.path.expandvars(root.strip())).expanduser()))) if root else None
        self.job = {"state": "copying", "root": root, "done": 0, "total": 0, "error": None, "leftovers": [],
                    "started": time.time()}
        self.task = asyncio.create_task(self._run(plan, root))
        return self.job

    def _staging(self, item: dict) -> Path:
        """При возврате на прежнее место копируем рядом со ссылкой, а затем переименовываем."""
        link = Path(item["path"])
        return link.with_name(f".{link.name}.restore") if _same(Path(item["dst"]), link) else Path(item["dst"])

    async def _run(self, plan: list[dict], root: str | None) -> None:
        job = self.job
        try:
            job["total"] = sum(await asyncio.gather(*(asyncio.to_thread(tree_size, Path(p["real"])) for p in plan)))

            def tick(size: int) -> None:
                job["done"] += size

            for item in plan:  # 1. копия, пока всё работает
                errors = await asyncio.to_thread(copy_tree, Path(item["real"]), self._staging(item), tick)
                if errors:
                    raise StorageError("Не удалось скопировать: " + "; ".join(errors[:3]))
            job["state"] = "waiting"
            deadline = time.monotonic() + WAIT_IDLE
            while True:  # 2. короткая подмена при остановленных процессах CLI
                try:
                    async with self.mgr.pause_cli("claude"), self.mgr.pause_cli("codex"):
                        job["state"] = "switching"
                        old = []
                        for item in plan:
                            old.append(await asyncio.to_thread(self._switch, item))
                    break
                except ValueError:
                    if job["state"] == "switching" or time.monotonic() > deadline:
                        raise
                    await asyncio.sleep(5)
            if root is not None or plan:
                save_json(self.path, {"root": root})
            job["state"] = "cleanup"  # 3. докопировать изменения и убрать старую копию
            for item, source in zip(plan, old):
                if source is None:
                    continue
                dst = Path(item["dst"])
                await asyncio.to_thread(copy_tree, source, dst)
                bad = await asyncio.to_thread(missing_in, source, dst)
                if bad:
                    log.warning("Перенос %s: не совпали %d файлов, старая копия оставлена", source, len(bad))
                    job["leftovers"].append(str(source))
                    continue
                await asyncio.to_thread(shutil.rmtree, source, ignore_errors=True)
                if source.exists():
                    job["leftovers"].append(str(source))
            job["state"] = "done"
        except Exception as e:
            if isinstance(e, (StorageError, ValueError)):
                log.warning("Перенос истории чатов не удался: %s", e)
            else:
                log.exception("Перенос истории чатов не удался")
            job["state"] = "error"
            job["error"] = str(e) if isinstance(e, (StorageError, ValueError, OSError)) else "Не удалось перенести папки"
        finally:
            job["finished"] = time.time()
            self.mgr.publish_all({"type": "sessions_changed"})

    def _switch(self, item: dict) -> Path | None:
        """Направляет путь CLI на новую папку. Возвращает старую копию для докопирования и удаления."""
        link, dst, real = Path(item["path"]), Path(item["dst"]), Path(item["real"])
        if _same(dst, link):  # возврат на прежнее место: вместо ссылки снова обычная папка
            staging = self._staging(item)
            if _is_link(link):
                _remove_link(link)
            try:
                os.rename(staging, link)
            except OSError:
                _make_link(link, real)
                raise
            return real
        dst.mkdir(parents=True, exist_ok=True)
        if _is_link(link):
            _remove_link(link)
            _make_link(link, dst)
            return real if real.is_dir() else None
        if not link.exists():
            _make_link(link, dst)
            return None
        backup = link.with_name(f".{link.name}.moved-{int(time.time())}")
        try:
            os.rename(link, backup)
        except PermissionError:
            raise StorageError(f"Папка {link} занята другой программой (Claude Desktop, Codex, терминал). "
                               "Закройте её и повторите перенос — уже скопированное повторно не копируется.") from None
        try:
            _make_link(link, dst)
        except OSError:
            if link.exists() and not _is_link(link):
                # Кто-то успел создать папку заново: забираем её содержимое и повторяем.
                copy_tree(link, dst)
                shutil.rmtree(link)
                _make_link(link, dst)
            else:
                os.rename(backup, link)
                raise
        return backup
