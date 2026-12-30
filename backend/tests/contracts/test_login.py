from dataclasses import replace
from unittest.mock import Mock

from app import auth


def test_failed_login_is_rate_limited_before_password_verification(client, state, monkeypatch):
    verify = Mock(return_value=False)
    monkeypatch.setattr(auth, "verify_password", verify)
    state.limiter = auth.LoginLimiter(per_ip=1)
    body = {"username": state.cfg.auth_user, "password": "wrong"}
    assert client.post("/api/auth/login", json=body).status_code == 401
    assert client.post("/api/auth/login", json=body).status_code == 429
    verify.assert_called_once()
    assert auth.COOKIE_NAME not in client.cookies


def test_telegram_login_checks_allowlist_and_token(client, state, monkeypatch):
    url = "/api/auth/telegram"
    body = {"init_data": "signed-data"}
    assert client.post(url, json=body).status_code == 404
    state.cfg = replace(state.cfg, tg_bot_token="bot", tg_allowed_ids=(42,))
    verify = Mock(side_effect=[None, {"id": 7}, {"id": 42}])
    monkeypatch.setattr(auth, "verify_telegram_init_data", verify)
    for _ in range(2):
        assert client.post(url, json=body).status_code == 403
    result = client.post(url, json=body).json()
    verify.assert_called_with("signed-data", "bot")
    client.headers["authorization"] = "Bearer " + result["token"]
    assert client.get("/api/auth/me").json()["authenticated"] is True
