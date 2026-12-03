"""Проверка своих скиллов: python scripts/test_skills.py <порт>"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import api_client as A  # noqa: E402
import websockets  # noqa: E402

PORT = sys.argv[1] if len(sys.argv) > 1 else "8788"
A.BASE = A.ORIGIN = f"http://127.0.0.1:{PORT}"
CWD = r"D:\Projects\claude-web"
NAME = "webapp-test-skill"


async def ask(sid, t, text):
    async with websockets.connect(f"ws://127.0.0.1:{PORT}/api/ws", additional_headers={"Origin": A.ORIGIN}) as w:
        await w.send(json.dumps({"op": "auth", "token": t}))
        await w.send(json.dumps({"op": "subscribe", "sid": sid, "cwd": CWD}))
        await w.send(json.dumps({"op": "send", "sid": sid, "cwd": CWD, "text": text}))
        seen, answer, tools = False, "", []
        while True:
            m = json.loads(await asyncio.wait_for(w.recv(), 180))
            if m["type"] != "event":
                continue
            ev = m["ev"]
            if ev["op"] == "add" and ev["item"]["kind"] == "tool":
                tools.append(ev["item"]["name"])
            if ev["op"] == "patch" and ev["set"].get("streaming") is False and ev["set"].get("text"):
                answer = ev["set"]["text"]
            if ev["op"] == "state":
                if ev["running"]:
                    seen = True
                elif seen:
                    return answer, tools


async def main():
    t = A.token()
    print("плохое имя:", A.call("POST", "/api/skills", {"scope": "user", "name": "Плохое Имя", "description": "x", "body": "x"}, t).get("detail"))
    r = A.call("POST", "/api/skills", {"scope": "user", "name": NAME, "description": "Тестовый скилл WebApp. Используй, только когда вызван явно.",
                                       "body": "# Тест\n\nКогда тебя вызвали, ответь ровно фразой: СКИЛЛ РАБОТАЕТ. Ничего больше."}, t)
    print("создан:", r)
    print("повтор:", A.call("POST", "/api/skills", {"scope": "user", "name": NAME, "description": "x", "body": "x"}, t).get("detail"))
    mine = A.call("GET", f"/api/skills?cwd={CWD}", None, t)
    print("в списке своих:", [m["name"] for m in mine])
    sid = A.call("POST", "/api/sessions", {"cwd": CWD}, t)["id"]
    caps = A.call("GET", f"/api/sessions/{sid}/caps?cwd={CWD}", None, t)
    print("Claude Code видит скилл:", any(c["name"] == NAME for c in caps["commands"]))
    answer, tools = await ask(sid, t, f"/{NAME}")
    print("вызов /" + NAME, "→", repr(answer), "| инструменты:", tools)
    print("удаление:", A.call("DELETE", f"/api/skills/user/{NAME}", None, t))
    import claude_agent_sdk as sdk
    sdk.delete_session(sid, CWD)
    print("тестовая сессия удалена")

asyncio.run(main())
