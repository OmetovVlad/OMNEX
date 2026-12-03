"""Обновляет URL общей кнопки, сохраняя название из BotFather.

Персональные переопределения разрешённых чатов сбрасываются на общую кнопку.

    python scripts/tg_menu.py <https-адрес WebApp>
"""
import json
import sys
import urllib.request
from pathlib import Path

from dotenv import dotenv_values

env = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
token = env["TELEGRAM_BOT_TOKEN"]
url = sys.argv[1].rstrip("/")


def call(method: str, **params):
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=json.dumps(params).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


response = call("getChatMenuButton")
if not response.get("ok") or response["result"].get("type") != "web_app":
    raise SystemExit("Сначала настройте общую кнопку Mini App в BotFather")
menu = response["result"]
if menu["web_app"]["url"].rstrip("/") != url:
    menu = {**menu, "web_app": {"url": url}}
    result = call("setChatMenuButton", menu_button=menu)
    if not result.get("ok"):
        raise SystemExit("Не удалось обновить URL общей кнопки")

inherited = 0
for uid in [int(x) for x in env["TELEGRAM_ALLOWED_IDS"].split(",") if x.strip()]:
    result = call("setChatMenuButton", chat_id=uid, menu_button={"type": "default"})
    if not result.get("ok"):
        raise SystemExit("Не удалось сбросить персональную кнопку")
    check = call("getChatMenuButton", chat_id=uid)
    if not check.get("ok") or check["result"] not in ({"type": "default"}, menu):
        raise SystemExit("Telegram не подтвердил наследование общей кнопки")
    inherited += 1
print(json.dumps({"default_menu": menu, "chats_using_default": inherited}, ensure_ascii=False))
