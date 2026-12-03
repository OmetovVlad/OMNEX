"""Проверка через публичный адрес: python scripts/check_public.py <url> <логин> <пароль> <totp-секрет>"""
import asyncio
import json
import sys
import time
import urllib.request
from http.cookiejar import CookieJar
from pathlib import Path

import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.auth import _totp  # noqa: E402

url, user, password, secret = sys.argv[1:5]
jar = CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
H = {"Content-Type": "application/json", "Origin": url, "User-Agent": "Mozilla/5.0"}

print("health:", op.open(urllib.request.Request(url + "/api/health", headers=H)).read().decode())
print("index:", op.open(urllib.request.Request(url + "/", headers=H)).read()[:40])
code = _totp(secret, int(time.time() // 30))
body = json.dumps({"username": user, "password": password, "code": code}).encode()
print("login:", op.open(urllib.request.Request(url + "/api/auth/login", data=body, headers=H, method="POST")).read().decode())
print("sessions:", len(json.loads(op.open(urllib.request.Request(url + "/api/sessions", headers=H)).read())))
cookie = "; ".join(f"{c.name}={c.value}" for c in jar)


async def ws():
    async with websockets.connect(url.replace("https", "wss") + "/api/ws",
                                  additional_headers={"Origin": url, "Cookie": cookie, "User-Agent": "Mozilla/5.0"}) as w:
        print("ws:", await w.recv())

asyncio.run(ws())
