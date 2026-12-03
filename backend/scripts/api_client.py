"""Локальный клиент API для проверок: вход через подписанные данные Telegram."""
import hashlib, hmac, json, time, urllib.parse, urllib.request
from pathlib import Path
from dotenv import dotenv_values

E = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
BASE = "http://127.0.0.1:8787"
ORIGIN = E["ALLOWED_ORIGINS"].split(",")[0]


def token() -> str:
    uid = int(E["TELEGRAM_ALLOWED_IDS"].split(",")[0])
    f = {"auth_date": str(int(time.time())), "user": json.dumps({"id": uid}, separators=(",", ":"))}
    sec = hmac.new(b"WebAppData", E["TELEGRAM_BOT_TOKEN"].encode(), hashlib.sha256).digest()
    f["hash"] = hmac.new(sec, "\n".join(f"{k}={v}" for k, v in sorted(f.items())).encode(), hashlib.sha256).hexdigest()
    return call("POST", "/api/auth/telegram", {"init_data": urllib.parse.urlencode(f)}, tok=None)["token"]


def call(method, path, body=None, tok=""):
    h = {"Content-Type": "application/json", "Origin": ORIGIN}
    if tok:
        h["Authorization"] = "Bearer " + tok
    r = urllib.request.Request(BASE + path, json.dumps(body).encode() if body is not None else None, h, method=method)
    try:
        return json.loads(urllib.request.urlopen(r, timeout=60).read())
    except urllib.error.HTTPError as e:
        return {"HTTP": e.code, **json.loads(e.read() or b"{}")}
