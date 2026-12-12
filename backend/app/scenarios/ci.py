"""GitHub Actions status of a commit, read with the user's Git credentials."""
from __future__ import annotations

import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import gitflow

_GITHUB = re.compile(r"github\.com[:/]+([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", re.I)


def github_repo(url: str) -> tuple[str, str] | None:
    match = _GITHUB.search(url.strip())
    return (match.group(1), match.group(2)) if match else None


def runs(repo_dir: str, remote: str, sha: str) -> dict:
    """{state: none|pending|success|failure|unavailable, runs: [...], error?}"""
    try:
        target = github_repo(gitflow.remote_url(repo_dir, remote))
    except gitflow.GitError as exc:
        return {"state": "unavailable", "runs": [], "error": str(exc)}
    if not target:
        return {"state": "unavailable", "runs": [], "error": "Репозиторий не на GitHub"}
    token = gitflow.credential("github.com")
    if not token:
        return {"state": "unavailable", "runs": [], "error": "Нет учётных данных GitHub в Git"}
    owner, name = target
    req = Request(f"https://api.github.com/repos/{owner}/{name}/actions/runs?head_sha={sha}&per_page=30",
                  headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                           "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "omnex-scenarios"})
    try:
        with urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        return {"state": "unavailable", "runs": [], "error": f"GitHub API: {exc.code}"}
    except (URLError, TimeoutError, ValueError) as exc:
        return {"state": "pending", "runs": [], "error": f"GitHub API недоступен: {exc}"}
    items = [{"name": r.get("name") or r.get("display_title") or "workflow", "status": r.get("status"),
              "conclusion": r.get("conclusion"), "url": r.get("html_url")} for r in data.get("workflow_runs") or []]
    if not items:
        return {"state": "none", "runs": []}
    if any(r["status"] != "completed" for r in items):
        return {"state": "pending", "runs": items}
    bad = [r for r in items if r["conclusion"] not in ("success", "skipped", "neutral")]
    return {"state": "failure" if bad else "success", "runs": items}
