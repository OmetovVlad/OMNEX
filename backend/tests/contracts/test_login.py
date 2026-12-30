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


def _successful_web_login(client, state, monkeypatch) -> dict:
    """Успешный вход по паролю на синтетических данных; возвращает JSON ответа."""
    monkeypatch.setattr(auth, "verify_password", Mock(return_value=True))
    state.totp = None
    result = client.post("/api/auth/login", json={"username": state.cfg.auth_user, "password": "secret"})
    assert result.status_code == 200
    return result.json()


def _telegram_login(client, state, monkeypatch, tg_id: int) -> dict:
    """Успешный вход через Telegram с заданным id на синтетических данных."""
    monkeypatch.setattr(auth, "verify_telegram_init_data", Mock(return_value={"id": tg_id}))
    state.cfg = replace(state.cfg, tg_bot_token="bot", tg_allowed_ids=(tg_id,))
    result = client.post("/api/auth/telegram", json={"init_data": "signed-data"})
    assert result.status_code == 200
    return result.json()


def test_web_scope_is_stable_across_token_reissue(client, state, monkeypatch):
    state.cfg = replace(state.cfg, cookie_secure=False)
    first = _successful_web_login(client, state, monkeypatch)
    token_one = client.cookies.get(auth.COOKIE_NAME)
    second = _successful_web_login(client, state, monkeypatch)
    token_two = client.cookies.get(auth.COOKIE_NAME)
    assert token_one and token_two and token_one != token_two  # токены реально перевыпущены
    scope = first["chatCacheScope"]
    assert isinstance(scope, str) and len(scope) == 64
    assert second["chatCacheScope"] == scope  # перевыпуск не меняет привязку кэша
    assert scope != state.cfg.secret_key.hex()  # секрет не выдаётся как ключ
    me = client.get("/api/auth/me").json()
    assert me["authenticated"] is True
    assert me["chatCacheScope"] == scope


def test_telegram_and_web_scopes_differ(client, state, monkeypatch):
    web_scope = _successful_web_login(client, state, monkeypatch)["chatCacheScope"]
    tg = _telegram_login(client, state, monkeypatch, 42)
    assert tg["token"]  # старое поле не тронуто
    assert tg["chatCacheScope"] != web_scope
    # /me по токену Telegram (подпись проверена) отдаёт тот же scope
    client.headers["authorization"] = "Bearer " + tg["token"]
    me = client.get("/api/auth/me").json()
    assert me["authenticated"] is True
    assert me["chatCacheScope"] == tg["chatCacheScope"]


def test_different_telegram_ids_get_different_scopes(client, state, monkeypatch):
    first = _telegram_login(client, state, monkeypatch, 42)["chatCacheScope"]
    second = _telegram_login(client, state, monkeypatch, 43)["chatCacheScope"]
    assert first != second


def test_no_chat_cache_scope_when_not_authenticated(client):
    client.headers["authorization"] = "Bearer broken.token"
    me = client.get("/api/auth/me").json()
    assert me["authenticated"] is False
    assert "chatCacheScope" not in me
