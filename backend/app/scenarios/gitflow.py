"""Git operations of scenario runs: worktrees, issue branches, publication by the server only.

All functions are blocking; the engine calls them in a thread. Agents never get push access: the
server publishes with its own environment, agents get a broken pushurl (see `agent_git_env`).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from ..accounts import NO_WINDOW
from .model import BRANCH

LOCKFILES = ("package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb")
BLOCKED_PUSH = "blocked://omnex-scenario-agents-cannot-push"
_SERVER_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "HUSKY": "0", "SKILLS_SYNC": "0",
               "GIT_EDITOR": "true", "GIT_SEQUENCE_EDITOR": "true", "LC_ALL": "C.UTF-8"}


class GitError(RuntimeError):
    pass


def _env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_CONFIG")}
    return {**env, **_SERVER_ENV, **(extra or {})}


def git(cwd: str | Path, *args: str, check: bool = True, timeout: int = 180, env: dict | None = None,
        stdin: str | None = None) -> str:
    try:
        proc = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=str(cwd), capture_output=True,
                              input=stdin.encode("utf-8") if stdin is not None else None, timeout=timeout,
                              env=_env(env), creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        raise GitError(f"git {' '.join(args[:2])}: превышено время ожидания") from None
    except FileNotFoundError:
        raise GitError("Git не найден") from None
    out = proc.stdout.decode("utf-8", "replace")
    if check and proc.returncode:
        err = proc.stderr.decode("utf-8", "replace").strip() or out.strip()
        raise GitError(f"git {' '.join(args[:2])}: {err[-1500:]}")
    return out


def ok(cwd: str | Path, *args: str, timeout: int = 180) -> bool:
    try:
        git(cwd, *args, timeout=timeout)
        return True
    except GitError:
        return False


def agent_git_env(remote: str) -> dict[str, str]:
    """Environment for agent sessions: any `git push` to the remote fails."""
    return {"GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": f"remote.{remote}.pushurl", "GIT_CONFIG_VALUE_0": BLOCKED_PUSH,
            "GIT_CONFIG_KEY_1": "push.default", "GIT_CONFIG_VALUE_1": "nothing"}


def valid_branch(name: str) -> bool:
    return bool(BRANCH.match(name or "")) and not name.endswith(".lock") and ok(".", "check-ref-format", "--branch", name)


def is_repo(path: str | Path) -> bool:
    return Path(path).is_dir() and ok(path, "rev-parse", "--git-dir")


def common_dir(repo: str | Path) -> Path:
    raw = git(repo, "rev-parse", "--git-common-dir").strip()
    path = Path(raw)
    return path if path.is_absolute() else (Path(repo) / path).resolve()


def fetch(repo: str | Path, remote: str) -> None:
    git(repo, "fetch", "--prune", "--quiet", remote, timeout=300)


def head(path: str | Path) -> str:
    return git(path, "rev-parse", "HEAD").strip()


def current_branch(path: str | Path) -> str | None:
    name = git(path, "branch", "--show-current").strip()
    return name or None


def tree(path: str | Path, rev: str = "HEAD") -> str:
    return git(path, "rev-parse", f"{rev}^{{tree}}").strip()


def dirty(path: str | Path) -> list[str]:
    return [line[3:] for line in git(path, "status", "--porcelain", "--untracked-files=normal").splitlines() if line.strip()]


def remote_sha(repo: str | Path, remote: str, branch: str) -> str | None:
    out = git(repo, "ls-remote", "--heads", remote, f"refs/heads/{branch}", timeout=120).strip()
    return out.split()[0] if out else None


def local_exists(repo: str | Path, branch: str) -> bool:
    return ok(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")


def worktree_of(repo: str | Path, branch: str) -> str | None:
    """Folder where the branch is checked out, if any."""
    current = None
    for line in git(repo, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            current = line[9:].strip()
        elif line.strip() == f"branch refs/heads/{branch}":
            return current
    return None


def find_issue_branch(repo: str | Path, remote: str, identifier: str) -> str | None:
    """The issue's existing branch: `feature/SL-123-…`, `fix/SL-123`, … — the most recent wins."""
    if not identifier:
        return None
    pattern = re.compile(rf"(^|/){re.escape(identifier)}($|[-_/])", re.I)
    out = git(repo, "for-each-ref", "--sort=-committerdate", "--format=%(refname)",
              "refs/heads", f"refs/remotes/{remote}")
    for ref in out.splitlines():
        if ref.startswith("refs/heads/"):
            name = ref[len("refs/heads/"):]
        elif ref.startswith(f"refs/remotes/{remote}/"):
            name = ref[len(f"refs/remotes/{remote}/"):]
            if name == "HEAD":
                continue
        else:
            continue
        if pattern.search(name):
            return name
    return None


def _is_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(os.path, "isjunction", lambda _: False)(path))


def _unlink(path: Path) -> None:
    """Removes a link or junction without touching its target."""
    if not _is_link(path):
        return
    try:
        os.unlink(path)
    except (IsADirectoryError, PermissionError, OSError):
        os.rmdir(path)


def _link_dir(target: Path, link: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        proc = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True,
                              creationflags=NO_WINDOW, timeout=30)
        if proc.returncode:
            raise GitError(f"Не удалось связать {link.name}: {proc.stdout.decode('cp866', 'replace').strip()}")
    else:
        os.symlink(target, link, target_is_directory=True)


def _exclude(repo: str | Path, names: list[str]) -> None:
    """Keep linked/copied files out of `git add -A` in every worktree."""
    path = common_dir(repo) / "info" / "exclude"
    path.parent.mkdir(parents=True, exist_ok=True)
    current = path.read_text("utf-8", "replace") if path.exists() else ""
    lines = set(current.splitlines())
    missing = [f"/{n.strip('/')}" for n in names if f"/{n.strip('/')}" not in lines]
    if missing:
        sep = "" if not current or current.endswith("\n") else "\n"
        path.write_text(current + sep + "# OMNEX scenarios\n" + "\n".join(missing) + "\n", "utf-8")


def unlink_dirs(path: str | Path, link_dirs: list[str]) -> None:
    for name in link_dirs:
        _unlink(Path(path) / name)


def prepare(repo: str, path: str, *, remote: str, base: str, branch: str, existing: str | None,
            copy_files: list[str], link_dirs: list[str], install: str, env: dict, log) -> dict:
    """Worktree with the issue branch. Re-entry keeps the existing worktree and its branch."""
    repo_path, work = Path(repo), Path(path)
    fetch(repo, remote)
    base_ref = f"{remote}/{base}"
    if not ok(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/{base_ref}"):
        raise GitError(f"На {remote} нет ветки {base}")
    reused = False
    if work.exists() and is_repo(work) and (work / ".git").is_file():
        reused = True
        name = current_branch(work)
        if name is None:
            attach(work, branch)
        elif name != branch:
            raise GitError(f"В рабочей копии открыта другая ветка: {name}")
        log(f"Рабочая копия уже есть: {work}")
    else:
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)
        work.parent.mkdir(parents=True, exist_ok=True)
        git(repo, "worktree", "prune")
        target = existing or branch
        if not valid_branch(target):
            raise GitError(f"Недопустимое имя ветки: {target}")
        elsewhere = worktree_of(repo, target)
        if elsewhere:
            raise GitError(f"Ветка {target} открыта в папке {elsewhere}. Переключите там ветку и повторите шаг.")
        has_local = local_exists(repo, target)
        has_remote = ok(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{target}")
        if has_local:
            git(repo, "worktree", "add", str(work), target)
            if has_remote and ok(work, "merge-base", "--is-ancestor", "HEAD", f"{remote}/{target}"):
                git(work, "merge", "--ff-only", "--quiet", f"{remote}/{target}")
            log(f"Ветка {target}: взята существующая локальная ветка")
        elif has_remote:
            git(repo, "worktree", "add", "--track", "-b", target, str(work), f"{remote}/{target}")
            log(f"Ветка {target}: взята с {remote}")
        else:
            git(repo, "worktree", "add", "--no-track", "-b", target, str(work), base_ref)
            log(f"Ветка {target} создана от {base_ref}")
        branch = target
    _exclude(repo, [*link_dirs, *copy_files])
    for name in copy_files:
        src, dst = repo_path / name, work / name
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    installed = _dependencies(repo_path, work, link_dirs, install, env, log)
    base_sha = git(work, "merge-base", base_ref, "HEAD").strip()
    return {"branch": current_branch(work) or branch, "base_sha": base_sha, "head": head(work),
            "existing": bool(existing), "reused": reused, "installed": installed}


def _dependencies(repo: Path, work: Path, link_dirs: list[str], install: str, env: dict, log) -> bool:
    def content(path: Path) -> bytes:
        return path.read_bytes().replace(b"\r\n", b"\n")

    same = all(content(repo / f) == content(work / f) if (repo / f).exists() and (work / f).exists()
               else (repo / f).exists() == (work / f).exists() for f in LOCKFILES)
    if same or not install.strip():
        for name in link_dirs:
            src, dst = repo / name, work / name
            if src.is_dir() and not dst.exists():
                _link_dir(src, dst)
        return False
    # Never run an installer through a link: it would rewrite the main copy's dependencies.
    unlink_dirs(work, link_dirs)
    log(f"Lock-файл отличается от основной копии — выполняю «{install}»")
    proc = subprocess.run(install, cwd=str(work), shell=True, capture_output=True, timeout=1800,
                          env={**os.environ, **env}, creationflags=NO_WINDOW)
    if proc.returncode:
        tail = (proc.stderr or proc.stdout).decode("utf-8", "replace")[-1500:]
        raise GitError(f"Установка зависимостей не удалась: {tail}")
    return True


def base_worktree(repo: str, path: str, remote: str, base: str) -> str:
    """Detached worktree at remote/base for read-only steps; reused and moved to the fresh base each time."""
    work = Path(path)
    fetch(repo, remote)
    ref = f"{remote}/{base}"
    if not ok(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/{ref}"):
        raise GitError(f"На {remote} нет ветки {base}")
    if work.exists() and (work / ".git").is_file() and is_repo(work):
        git(work, "checkout", "--quiet", "--force", "--detach", ref)
        git(work, "clean", "-fdq")
    else:
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)
        work.parent.mkdir(parents=True, exist_ok=True)
        git(repo, "worktree", "prune")
        git(repo, "worktree", "add", "--detach", str(work), ref)
    return head(work)


def detach(path: str | Path) -> None:
    """Releases the branch so the user can check it out in the main folder; files stay as they are."""
    if current_branch(path):
        git(path, "checkout", "--quiet", "--detach")


def attach(path: str | Path, branch: str) -> None:
    if current_branch(path) == branch:
        return
    repo_dir = Path(path)
    elsewhere = worktree_of(repo_dir, branch)
    if elsewhere and Path(elsewhere).resolve() != repo_dir.resolve():
        raise GitError(f"Ветка {branch} открыта в папке {elsewhere}. Переключите там ветку и повторите шаг.")
    if head(path) != git(path, "rev-parse", f"refs/heads/{branch}").strip():
        # Someone moved the branch (e.g. committed in the main folder): follow it if it only went forward.
        if ok(path, "merge-base", "--is-ancestor", "HEAD", f"refs/heads/{branch}"):
            git(path, "checkout", "--quiet", branch)
            return
        raise GitError(f"Ветка {branch} разошлась с рабочей копией — проверьте её вручную")
    git(path, "checkout", "--quiet", branch)


def reset_to(path: str | Path, sha: str) -> None:
    git(path, "reset", "--hard", "--quiet", sha)


def commits(path: str | Path, base: str, limit: int = 200) -> list[dict]:
    out = git(path, "log", f"--max-count={limit}", "--format=%H%x09%h%x09%s", f"{base}..HEAD")
    return [dict(zip(("sha", "short", "subject"), line.split("\t", 2))) for line in out.splitlines() if line.count("\t") >= 2]


def diff(path: str | Path, base: str, limit: int = 600_000) -> dict:
    files = []
    for line in git(path, "diff", "--numstat", "-M", f"{base}...HEAD").splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3:
            files.append({"path": parts[2], "added": int(parts[0]) if parts[0].isdigit() else 0,
                          "removed": int(parts[1]) if parts[1].isdigit() else 0, "binary": parts[0] == "-"})
    patch = git(path, "diff", "-M", f"{base}...HEAD")
    return {"base": base, "head": head(path), "files": files, "patch": patch[:limit], "truncated": len(patch) > limit}


def _protected(branch: str, protected: list[str]) -> None:
    if branch.casefold() in {p.casefold() for p in protected}:
        raise GitError(f"Ветка {branch} защищена: сценарий в неё не публикует")


def push(path: str | Path, *, remote: str, branch: str, protected: list[str]) -> dict:
    _protected(branch, protected)
    if not valid_branch(branch):
        raise GitError(f"Недопустимое имя ветки: {branch}")
    sha = head(path)
    remote_head = remote_sha(path, remote, branch)
    args = ["push", "--quiet", remote, f"{sha}:refs/heads/{branch}"]
    forced = False
    if remote_head and remote_head != sha:
        if not ok(path, "cat-file", "-e", f"{remote_head}^{{commit}}"):
            fetch(path, remote)
        if not ok(path, "merge-base", "--is-ancestor", remote_head, sha):
            args.insert(1, f"--force-with-lease=refs/heads/{branch}:{remote_head}")
            forced = True
    if remote_head != sha:
        git(path, *args, timeout=300)
    ok(path, "fetch", "--quiet", remote, f"refs/heads/{branch}:refs/remotes/{remote}/{branch}")
    return {"sha": sha, "forced": forced, "unchanged": remote_head == sha}


def merge(repo: str, tmp: str, *, remote: str, branch: str, target: str, protected: list[str], log) -> dict:
    """Merges remote/branch into remote/target in a temporary worktree and pushes. Conflicts publish nothing."""
    _protected(target, protected)
    if not valid_branch(target) or not valid_branch(branch):
        raise GitError("Недопустимое имя ветки")
    message = f"Merge remote-tracking branch '{remote}/{branch}' into {target}"
    for attempt in range(3):
        fetch(repo, remote)
        if not ok(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/{remote}/{target}"):
            raise GitError(f"На {remote} нет ветки {target}")
        if ok(repo, "merge-base", "--is-ancestor", f"{remote}/{branch}", f"{remote}/{target}"):
            sha = git(repo, "rev-parse", f"{remote}/{target}").strip()
            log(f"{branch} уже есть в {target}")
            return {"sha": sha, "conflicts": [], "already": True}
        work = Path(tmp)
        remove_worktree(repo, work, [])
        git(repo, "worktree", "add", "--detach", str(work), f"{remote}/{target}")
        try:
            merged = ok(work, "merge", "--no-ff", "--no-edit", "-m", message, f"{remote}/{branch}", timeout=300)
            if not merged:
                conflicts = git(work, "diff", "--name-only", "--diff-filter=U").split()
                ok(work, "merge", "--abort")
                return {"sha": None, "conflicts": conflicts or ["(не удалось определить файлы)"], "already": False}
            sha = head(work)
            try:
                git(work, "push", "--quiet", remote, f"{sha}:refs/heads/{target}", timeout=300)
            except GitError as exc:
                if attempt < 2 and ("rejected" in str(exc) or "fetch first" in str(exc) or "non-fast-forward" in str(exc)):
                    log(f"{target} изменилась во время слияния — повторяю")
                    continue
                raise
            return {"sha": sha, "conflicts": [], "already": False}
        finally:
            remove_worktree(repo, work, [])
    raise GitError(f"Не удалось опубликовать слияние в {target}: ветка постоянно меняется")


def remove_worktree(repo: str | Path, path: str | Path, link_dirs: list[str]) -> None:
    work = Path(path)
    if not work.exists():
        ok(repo, "worktree", "prune")
        return
    unlink_dirs(work, link_dirs)
    for child in work.iterdir():
        if _is_link(child):
            _unlink(child)
    if not ok(repo, "worktree", "remove", "--force", str(work)):
        shutil.rmtree(work, ignore_errors=True)
    ok(repo, "worktree", "prune")


def remote_url(repo: str | Path, remote: str) -> str:
    return git(repo, "remote", "get-url", remote).strip()


def credential(host: str) -> str | None:
    """Token from the user's Git credential helper, without interactive prompts."""
    try:
        proc = subprocess.run(["git", "credential", "fill"], input=f"protocol=https\nhost={host}\n\n".encode(),
                              capture_output=True, timeout=20, env=_env(), creationflags=NO_WINDOW)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None
    if proc.returncode:
        return None
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("password="):
            return line[9:].strip() or None
    return None
