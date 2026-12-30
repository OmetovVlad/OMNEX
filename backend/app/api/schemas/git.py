from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class GitRepos(BaseModel):
    paths: list[str] = []


class GitPath(BaseModel):
    path: str


class GitCheckout(GitPath):
    branch: str
    track: str | None = None
    create: bool = False
    start: str | None = None
    stash: bool = False


class GitBranchDelete(GitPath):
    branch: str
    force: bool = False


class GitSync(GitPath):
    op: Literal["fetch", "pull", "push"]


class GitStage(GitPath):
    files: list[str] = []
    stage: bool = True


class GitCommit(GitPath):
    message: str
    all: bool = False
    amend: bool = False


class GitAction(GitPath):
    action: str
    args: dict = {}


class GitStash(GitPath):
    action: Literal["push", "pop", "apply", "drop"]
    index: int = 0
    message: str = ""
