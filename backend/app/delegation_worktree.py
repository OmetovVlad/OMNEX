"""Capture a Git snapshot and export only the executor's changes."""

from __future__ import annotations

from pathlib import Path
import os
import shutil
import time

from fastapi import HTTPException

from . import gitops


def _git(cwd: Path, *args: str, stdin: bytes | None = None) -> bytes:
    try:
        result = gitops._run(cwd, ("-c", f"core.hooksPath={os.devnull}", *args), timeout=30, stdin=stdin)
    except HTTPException as exc:
        raise ValueError(exc.detail) from None
    if result.returncode:
        raise ValueError(gitops._failure(result))
    return result.stdout


class Worktree:
    def __init__(self, cwd: str, path: Path, path_allowed):
        self.source = Path(cwd)
        self.root: Path | None = None
        self.path = path
        self.path_allowed = path_allowed
        self.created = False
        self.baseline = ""

    def create(self) -> str:
        try:
            self.root = Path(_git(self.source, "rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve()
            base = _git(self.root, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
        except ValueError:
            raise ValueError("Для правок нужен Git-репозиторий с первым коммитом") from None
        if not self.path_allowed(str(self.root)):
            raise ValueError("Корень Git-репозитория вне разрешённых папок")
        relative = self.source.resolve().relative_to(self.root)
        changes = _git(self.root, "diff", "--binary", "--no-ext-diff", base, "--")
        files = _git(self.root, "ls-files", "--others", "--exclude-standard", "-z").decode("utf-8").split("\0")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.parent.resolve() != self.path.parent or self.path.exists():
            raise ValueError("Папка для Git worktree уже занята или перенаправлена")
        self.created = True
        _git(self.root, "worktree", "add", "--detach", str(self.path), base)
        if changes:
            _git(self.path, "apply", "--binary", "--index", "--whitespace=nowarn", "-", stdin=changes)
        for name in filter(None, files):
            source = self.root / name
            target = self.path / name
            if source.is_symlink() or source.resolve() != source or target.resolve() != target or not source.is_file():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        _git(self.path, "add", "-A", "--")
        self.baseline = _git(self.path, "write-tree").decode("ascii").strip()
        target_cwd = self.path / relative
        target_cwd.mkdir(parents=True, exist_ok=True)
        return str(target_cwd)

    def diff(self) -> bytes:
        _git(self.path, "add", "-A", "--")
        return _git(self.path, "diff", "--cached", "--binary", "--no-ext-diff", self.baseline, "--")

    def close(self) -> None:
        if self.created and self.root is not None:
            for delay in (0, 0.2, 0.6, 1.2):
                if delay:
                    time.sleep(delay)
                if self.path.is_symlink() or self.path.is_junction() or self.path.parent.resolve() != self.path.parent:
                    raise ValueError("Папка рабочей копии была перенаправлена")
                try:
                    _git(self.root, "worktree", "remove", "--force", str(self.path))
                except ValueError as exc:
                    # The CLI or its shell may still be releasing an open directory handle on Windows.
                    error = str(exc)
                    if "is not a working tree" in error:
                        if self.path.exists():
                            # Git can unregister the worktree before it finishes removing the directory.
                            if self.path.resolve() != self.path:
                                raise ValueError("Папка рабочей копии была перенаправлена") from exc
                            try:
                                shutil.rmtree(self.path)
                            except PermissionError:
                                if delay == 1.2:
                                    raise
                                continue
                        self.created = False
                        return
                    if os.name != "nt" or "Permission denied" not in error or delay == 1.2:
                        raise
                else:
                    self.created = False
                    return
