from __future__ import annotations

import asyncio

from fastapi import APIRouter

from app import gitops
from app.api.dependencies import ConfigDep, ManagerDep
from app.api.schemas.git import (
    GitAction,
    GitBranchDelete,
    GitCheckout,
    GitCommit,
    GitRepos,
    GitStage,
    GitStash,
    GitSync,
)

router = APIRouter()


@router.post("/git/repos")
async def git_repos(cfg: ConfigDep, mgr: ManagerDep, body: GitRepos) -> list[dict]:
    # Репозиторий проекта может быть в любой из его папок, а не только в папке чата.
    paths = list(body.paths)
    for path in body.paths:
        project = mgr.projects.find_by_folder(path)
        if project:
            paths += [folder["path"] for folder in project["folders"]]
    return await asyncio.to_thread(gitops.repos, cfg, paths)


@router.get("/git/status")
async def git_status(cfg: ConfigDep, path: str) -> dict:
    return await asyncio.to_thread(gitops.status, cfg, path)


@router.get("/git/branches")
async def git_branches(cfg: ConfigDep, path: str) -> dict:
    return await asyncio.to_thread(gitops.branches, cfg, path)


@router.get("/git/log")
async def git_log(
    cfg: ConfigDep,
    path: str,
    ref: str | None = None,
    skip: int = 0,
    limit: int = 50,
    all: bool = False,
    search: str | None = None,
    mode: str = "message",
    file: str | None = None,
) -> dict:
    return await asyncio.to_thread(gitops.log, cfg, path, ref, skip, limit, all, search, mode, file)


@router.get("/git/commit")
async def git_commit_info(cfg: ConfigDep, path: str, commit: str) -> dict:
    return await asyncio.to_thread(gitops.commit_info, cfg, path, commit)


@router.get("/git/commit-diff")
async def git_commit_diff(
    cfg: ConfigDep,
    path: str,
    commit: str,
    file: str,
    orig: str | None = None,
    untracked: bool = False,
    context: int | None = None,
    ignore_ws: bool = False,
    base: str | None = None,
) -> dict:
    return await asyncio.to_thread(
        gitops.commit_diff, cfg, path, commit, file, orig, untracked, context, ignore_ws, base
    )


@router.get("/git/compare")
async def git_compare(cfg: ConfigDep, path: str, base: str, commit: str) -> dict:
    return await asyncio.to_thread(gitops.compare, cfg, path, base, commit)


@router.get("/git/blame")
async def git_blame(
    cfg: ConfigDep, path: str, file: str, rev: str | None = None, ignore_ws: bool = False
) -> dict:
    return await asyncio.to_thread(gitops.blame, cfg, path, file, rev, ignore_ws)


@router.get("/git/rebase-plan")
async def git_rebase_plan(cfg: ConfigDep, path: str, base: str | None = None) -> dict:
    return await asyncio.to_thread(gitops.rebase_plan, cfg, path, base)


@router.get("/git/head-message")
async def git_head_message(cfg: ConfigDep, path: str) -> dict:
    return await asyncio.to_thread(gitops.head_message, cfg, path)


@router.post("/git/action")
async def git_action(cfg: ConfigDep, body: GitAction) -> dict:
    return await asyncio.to_thread(gitops.action, cfg, body.path, body.action, body.args)


@router.get("/git/show")
async def git_show(cfg: ConfigDep, path: str, commit: str) -> dict:
    return await asyncio.to_thread(gitops.show, cfg, path, commit)


@router.get("/git/diff")
async def git_diff(
    cfg: ConfigDep,
    path: str,
    file: str,
    orig: str | None = None,
    untracked: bool = False,
    mode: str | None = None,
    context: int | None = None,
    ignore_ws: bool = False,
) -> dict:
    return await asyncio.to_thread(gitops.diff, cfg, path, file, orig, untracked, mode, context, ignore_ws)


@router.post("/git/checkout")
async def git_checkout(cfg: ConfigDep, body: GitCheckout) -> dict:
    return await asyncio.to_thread(
        gitops.checkout, cfg, body.path, body.branch, body.track, body.create, body.start, body.stash
    )


@router.post("/git/branch/delete")
async def git_branch_delete(cfg: ConfigDep, body: GitBranchDelete) -> dict:
    return await asyncio.to_thread(gitops.delete_branch, cfg, body.path, body.branch, body.force)


@router.post("/git/sync")
async def git_sync(cfg: ConfigDep, body: GitSync) -> dict:
    return await asyncio.to_thread(gitops.sync, cfg, body.path, body.op)


@router.post("/git/stage")
async def git_stage(cfg: ConfigDep, body: GitStage) -> dict:
    return await asyncio.to_thread(gitops.stage, cfg, body.path, body.files, body.stage)


@router.post("/git/commit")
async def git_commit(cfg: ConfigDep, body: GitCommit) -> dict:
    return await asyncio.to_thread(gitops.commit, cfg, body.path, body.message, body.all, body.amend)


@router.post("/git/stash")
async def git_stash(cfg: ConfigDep, body: GitStash) -> dict:
    return await asyncio.to_thread(gitops.stash, cfg, body.path, body.action, body.index, body.message)
