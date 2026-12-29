import asyncio
import os

from app.core.exceptions import InvalidInput
from app.scenarios import gitflow, linear


async def run_diff(run: dict) -> dict:
    base = run.get("base_sha")
    project = run["snapshot"]["project"]
    work = run.get("workspace")
    cwd = work if work and os.path.isdir(work) else project["cwd"]
    if not base or not run.get("branch"):
        return {"base": None, "head": None, "files": [], "patch": "", "truncated": False}

    def collect() -> dict:
        if cwd == project["cwd"]:
            # The worktree is gone: compare the branch itself (it stays in the repository).
            head = gitflow.git(cwd, "rev-parse", f"refs/heads/{run['branch']}", check=False).strip()
            if not head:
                return {"base": base, "head": None, "files": [], "patch": "", "truncated": False}
            files = []
            for line in gitflow.git(cwd, "diff", "--numstat", "-M", f"{base}...{head}").splitlines():
                parts = line.split("\t", 2)
                if len(parts) == 3:
                    files.append(
                        {
                            "path": parts[2],
                            "added": int(parts[0]) if parts[0].isdigit() else 0,
                            "removed": int(parts[1]) if parts[1].isdigit() else 0,
                            "binary": parts[0] == "-",
                        }
                    )
            patch = gitflow.git(cwd, "diff", "-M", f"{base}...{head}")
            return {
                "base": base,
                "head": head,
                "files": files,
                "patch": patch[:600_000],
                "truncated": len(patch) > 600_000,
            }
        return gitflow.diff(cwd, base)

    try:
        return await asyncio.to_thread(collect)
    except gitflow.GitError as exc:
        raise InvalidInput(str(exc)) from None


async def linear_status() -> dict:
    if not linear.configured():
        return {
            "ok": False,
            "error": "Linear не подключён: установите аддон Linear в Маркетплейсе и укажите ключ API",
        }
    try:
        viewer, teams = await asyncio.gather(
            asyncio.to_thread(linear.viewer), asyncio.to_thread(linear.teams)
        )
    except linear.LinearError as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "viewer": {"name": viewer.get("displayName") or viewer.get("name"), "full_name": viewer.get("name")},
        "teams": [{"key": t["key"], "name": t["name"]} for t in teams],
    }


async def linear_team(key: str) -> dict:
    try:
        meta = await asyncio.to_thread(linear.team_meta, key)
    except linear.LinearError as exc:
        return {"states": [], "labels": [], "error": str(exc)}
    return {
        "states": [{"name": s["name"], "type": s["type"]} for s in meta["states"]],
        "labels": meta["labels"],
    }
