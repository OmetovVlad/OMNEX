import subprocess

import pytest


@pytest.fixture
def repo(project_dir, monkeypatch):
    for key in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_CONFIG_COUNT",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(project_dir.parent / "empty.gitconfig"))

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=project_dir, text=True).strip()

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    (project_dir / "note.txt").write_bytes(b"one\n")
    git("add", "note.txt")
    git("commit", "-qm", "first")
    return git


def test_commit_and_history(client, project_dir, repo):
    path = str(project_dir)

    def get(operation, **params):
        response = client.get("/api/v1/git/" + operation, params={"path": path, **params})
        assert response.status_code == 200, response.text
        return response.json()

    first = repo("rev-parse", "HEAD")
    file = project_dir / "note.txt"
    file.write_bytes(b"one\ntwo\n")
    assert get("status")["branch"] == "main"
    assert "+two" in get("diff", file=file.name)["patch"]
    result = client.post("/api/git/stage", json={"path": path, "files": [file.name]})
    assert result.status_code == 200
    assert repo("diff", "--cached", "--name-only") == file.name
    result = client.post("/api/git/commit", json={"path": path, "message": " second "}).json()
    head = repo("rev-parse", "HEAD")
    assert head != first and head.startswith(result["commit"])
    assert result["status"]["files"] == []
    assert get("head-message")["message"] == "second"
    assert get("commit", commit=head)["hash"] == head
    assert get("show", commit=head)["parents"] == [first]
    assert "+two" in get("commit-diff", commit=head, file=file.name)["patch"]
    assert get("compare", commit=head, base=first)["total"] == 1
    assert len(get("blame", file=file.name)["lines"]) == 2
    assert len(get("rebase-plan", base=first)["commits"]) == 1
    assert [row["hash"] for row in get("log")["commits"]] == [head, first]
    assert get("log", limit=1)["more"] is True


def test_branches_stash_and_tags(client, project_dir, repo):
    path = str(project_dir)

    def post(operation, **params):
        response = client.post("/api/v1/git/" + operation, json={"path": path, **params})
        assert response.status_code == 200, response.text
        return response.json()["status"]

    assert post("checkout", branch="work", create=True)["branch"] == "work"
    assert client.get("/api/git/branches", params={"path": path}).json()["current"] == "work"
    file = project_dir / "note.txt"
    file.write_bytes(b"draft")
    assert post("stash", action="push", message="test")["files"] == []
    assert file.read_bytes() == b"one\n"
    assert post("checkout", branch="main")["branch"] == "main"
    post("branch/delete", branch="work")
    assert repo("branch", "--list", "work") == ""
    post("stash", action="pop")
    assert file.read_bytes() == b"draft"
    post("action", action="tag.create", args={"name": "v1"})
    assert repo("tag", "--list") == "v1"
    assert client.post("/api/git/sync", json={"path": path, "op": "fetch"}).status_code == 409
    # A local bare repository exercises fetch without network access.
    remote = project_dir.parent / "origin.git"
    repo("init", "--bare", "-q", str(remote))
    repo("remote", "add", "origin", str(remote))
    post("sync", op="fetch")
