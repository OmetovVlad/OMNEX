from unittest.mock import AsyncMock, Mock

import pytest

from app.accounts import LoginJob
from app.integrations import providers
from app.limit_resets import ResetError


@pytest.fixture
def provider(client, monkeypatch):
    fetch = Mock(return_value=[{"value": "vendor/a", "displayName": "A"}])
    monkeypatch.setattr(providers, "fetch_models", fetch)
    response = client.post(
        "/api/v1/accounts/api",
        json={"base_url": "https://provider.invalid/", "name": "API", "token": " secret-key "},
    )
    assert response.status_code == 200, response.text
    fetch.assert_called_once_with("https://provider.invalid", "secret-key")
    assert "secret-key" not in response.text
    return response.json()["defaultAccount"]["api"]


def test_provider_lifecycle(client, provider, state, monkeypatch):
    url = "/api/accounts/" + provider
    monkeypatch.setattr(state.mgr.accounts, "statuses", AsyncMock())
    response = client.get("/api/accounts")
    assert "secret-key" not in response.text
    assert response.json()["defaultAccount"]["api"] == provider
    renamed = client.patch(url, json={"name": "Renamed"}).json()
    assert any(a["id"] == provider and a["name"] == "Renamed" for a in renamed["accounts"])
    assert client.post("/api/accounts/default", json={"id": provider, "engine": "api"}).status_code == 200
    assert client.post(url + "/relogin").status_code == 400
    assert client.get(url + "/login").status_code == 404
    providers.fetch_models.return_value = [{"value": "vendor/b", "displayName": "B"}]
    assert client.post(url + "/models").status_code == 200

    def models():
        rows = client.get("/api/delegation/models", params={"account": provider}).json()
        return [r["value"] for r in rows]

    assert models() == ["vendor/b"]
    manual = {"model_id": "vendor/custom", "enabled": True}
    assert client.put(url + "/models/manual", json=manual).status_code == 200
    assert set(models()) == {"vendor/b", "vendor/custom"}
    assert client.put(url + "/models/manual-only", json={"enabled": True}).status_code == 200
    assert (
        next(a for a in client.get("/api/accounts").json()["accounts"] if a["id"] == provider)[
            "only_manual_models"
        ]
        is True
    )
    assert client.put(url + "/models/manual", json={**manual, "enabled": False}).status_code == 200
    assert models() == ["vendor/b"]
    deleted = client.delete(url).json()
    assert not any(a["id"] == provider for a in deleted["accounts"])
    assert client.get("/api/delegation/models", params={"account": provider}).status_code == 404


def test_failed_provider_refresh_preserves_catalog(client, provider):
    providers.fetch_models.side_effect = OSError("offline")
    assert client.post(f"/api/accounts/{provider}/models").status_code == 400
    models = client.get("/api/delegation/models", params={"account": provider}).json()
    assert [row["value"] for row in models] == ["vendor/a"]


def test_managed_login(client, state, monkeypatch):
    # Exercise account registration and polling without launching the CLI.
    monkeypatch.setattr(LoginJob, "run", AsyncMock())
    created = client.post("/api/accounts", json={"engine": "claude", "name": "Personal"}).json()
    url = "/api/accounts/" + created["id"]
    assert client.get(url + "/login").json() == created
    assert client.post(url + "/login/code", json={"code": "123"}).status_code == 400
    job = state.mgr.accounts.jobs[created["id"]]
    submit = AsyncMock()
    monkeypatch.setattr(job, "submit", submit)
    assert client.post(url + "/login/code", json={"code": "123"}).json() == created
    submit.assert_awaited_once_with("123")
    assert client.delete(url + "/login").status_code == 200
    again = client.post(url + "/relogin").json()
    assert again["id"] == created["id"]
    assert state.mgr.accounts.jobs[created["id"]] is not job


def test_team_and_account_binding(client, provider, project_dir, state):
    cwd = {"cwd": str(project_dir)}
    team = {
        "workers": [{"name": "Reviewer", "account": provider, "model": "vendor/a", "access": "read_only"}]
    }
    assert client.put("/api/delegation/team", params=cwd, json=team).status_code == 400
    team["workers"][0]["account"] = state.mgr.accounts.create("claude", "Review").id
    assert client.put("/api/delegation/team", params=cwd, json=team).json() == team
    assert client.get("/api/delegation/team", params=cwd).json() == team
    sid = client.post("/api/sessions", json=cwd).json()["id"]
    url = f"/api/sessions/{sid}/account"
    assert client.post(url, json={"engine": "claude", "id": provider}).status_code == 400
    result = client.post(url, json={"engine": "api", "id": provider}).json()
    assert result["accounts"]["api"] == provider


def test_limits_and_reset_notifications(client, state, monkeypatch):
    mgr = state.mgr
    monkeypatch.setattr(mgr.accounts, "prepare", Mock())
    monkeypatch.setattr(mgr.codex_limits, "get", AsyncMock(return_value={"used": 10}))
    assert client.get("/api/limits/codex").json() == {"limits": {"used": 10}}
    assert client.get("/api/limits/codex?account=unknown").status_code == 400
    monkeypatch.setattr(mgr.claude_resets, "get", AsyncMock(return_value={"left": 1}))
    use = AsyncMock(return_value={"message": "done", "cleared": ["weekly"], "weeklyResetsAt": 42})
    monkeypatch.setattr(mgr.claude_resets, "use", use)
    monkeypatch.setattr(mgr, "limits_cleared", Mock())
    monkeypatch.setattr(mgr, "publish_all", Mock())
    url = "/api/limits/claude/resets"
    assert client.get(url).json() == {"resets": {"left": 1}}
    assert client.post(url, json={"grant": "one"}).json() == {"message": "done"}
    account, grant = use.await_args.args
    assert grant == "one"
    mgr.limits_cleared.assert_called_once_with(account.id, ["weekly"], 42)
    use.side_effect = ResetError("used")
    assert client.post(url, json={"grant": "one"}).status_code == 409
    mgr.limits_cleared.assert_called_once()
    assert mgr.publish_all.call_count == 2
    mgr.publish_all.assert_called_with({"type": "limit_resets", "id": account.id, "resets": {"left": 1}})
    assert client.get("/api/activity").json()["feed"] == []


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("post", "", {"name": " ", "engine": "claude"}),
        ("post", "/api", {"name": "Demo", "token": "abc", "base_url": "bad"}),
        ("put", "/missing/models/manual", {"model_id": "x", "enabled": True}),
        ("put", "/missing/models/manual-only", {"enabled": True}),
        ("patch", "/missing", {"name": "New"}),
        ("delete", "/missing", None),
        ("post", "/default", {"engine": "api", "id": "missing"}),
    ],
)
def test_bad_account_commands(client, method, path, body):
    assert client.request(method, "/api/accounts" + path, json=body).status_code == 400


@pytest.mark.parametrize(
    "headers,local",
    [
        ({"x-real-ip": "127.0.0.1"}, True),
        ({"x-real-ip": "invalid"}, False),
        ({"x-real-ip": "127.0.0.1", "cf-connecting-ip": "192.0.2.1"}, False),
    ],
)
def test_codex_local_login_requires_direct_loopback(client, state, monkeypatch, headers, local):
    monkeypatch.setattr(LoginJob, "run", AsyncMock())
    result = client.post(
        "/api/accounts", headers={"host": "localhost", **headers}, json={"engine": "codex", "name": "Dev"}
    )
    job = state.mgr.accounts.jobs[result.json()["id"]]
    assert job.local is local


@pytest.mark.asyncio
async def test_cached_claude_models_survive_transient_failure(state, monkeypatch):
    from app.services import model_catalog

    sdk_client = AsyncMock()
    sdk_client.__aenter__.return_value = sdk_client
    sdk_client.get_server_info.side_effect = [
        {"models": [{"value": "custom", "displayName": "Custom", "private": "hidden"}]},
        {},
        OSError("offline"),
    ]
    monkeypatch.setattr(model_catalog.sdk, "ClaudeSDKClient", Mock(return_value=sdk_client))
    monkeypatch.setattr(model_catalog, "cli_binary", lambda *_: "claude")
    assert await model_catalog.refresh_models(state.cfg, state.mgr)
    for _ in range(2):
        assert not await model_catalog.refresh_models(state.cfg, state.mgr)
        (model,) = model_catalog.cached_models(state.cfg)
        assert model["value"] == "custom" and "private" not in model
