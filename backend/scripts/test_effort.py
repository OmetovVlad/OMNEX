"""Проверка модели и уровня размышления: python scripts/test_effort.py <порт>"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import api_client as A  # noqa: E402
import websockets  # noqa: E402

PORT = sys.argv[1] if len(sys.argv) > 1 else "8788"
A.BASE = f"http://127.0.0.1:{PORT}"
A.ORIGIN = A.BASE
CWD = r"D:\Projects\claude-web"


async def turn(w, sid, text):
    await w.send(json.dumps({"op": "send", "sid": sid, "cwd": CWD, "text": text}))
    seen, model, answer = False, None, ""
    while True:
        m = json.loads(await asyncio.wait_for(w.recv(), 180))
        if m["type"] == "error":
            return f"ОШИБКА: {m['text']}", None
        if m["type"] != "event":
            continue
        ev = m["ev"]
        if ev["op"] == "state":
            model = ev.get("model") or model
            if ev["running"]:
                seen = True
            elif seen:
                return answer, model
        if ev["op"] == "add" and ev["item"]["kind"] == "error":
            return "ОШИБКА: " + ev["item"]["text"], model
        if ev["op"] == "patch" and ev["set"].get("streaming") is False and "text" in ev["set"]:
            answer = ev["set"]["text"]


async def main():
    t = A.token()
    meta = A.call("GET", "/api/meta", None, t)
    print("моделей в каталоге:", len(meta["models"]), "| уровни:", meta["efforts"])
    sid = A.call("POST", "/api/sessions", {"cwd": CWD}, t)["id"]
    async with websockets.connect(f"ws://127.0.0.1:{PORT}/api/ws", additional_headers={"Origin": A.ORIGIN}) as w:
        await w.send(json.dumps({"op": "auth", "token": t}))
        await w.send(json.dumps({"op": "subscribe", "sid": sid, "cwd": CWD}))
        await w.send(json.dumps({"op": "prefs", "sid": sid, "model": "sonnet", "effort": "low"}))
        a, model = await turn(w, sid, "Ответь одним словом: раз")
        print(f"1) sonnet/low → модель {model}, ответ: {a!r}")
        await w.send(json.dumps({"op": "prefs", "sid": sid, "effort": "high"}))
        await asyncio.sleep(1)
        a, model = await turn(w, sid, "Ответь одним словом: два")
        print(f"2) после смены на high → модель {model}, ответ: {a!r}")
        await w.send(json.dumps({"op": "prefs", "sid": sid, "effort": "bogus"}))
        m = json.loads(await asyncio.wait_for(w.recv(), 10))
        while m["type"] not in ("error", "prefs"):
            m = json.loads(await asyncio.wait_for(w.recv(), 10))
        print("3) неверный уровень:", m.get("text") or m)
    import claude_agent_sdk as sdk
    sdk.delete_session(sid, CWD)
    print("тестовая сессия удалена")

asyncio.run(main())
