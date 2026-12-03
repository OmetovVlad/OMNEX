"""Проверка возможностей сессии и слэш-команд: python scripts/test_caps.py <порт>"""
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
import api_client as A  # noqa: E402
import websockets  # noqa: E402

PORT = sys.argv[1] if len(sys.argv) > 1 else "8788"
A.BASE = A.ORIGIN = f"http://127.0.0.1:{PORT}"
CWD = r"D:\Projects\claude-web"


async def turn(w, sid, text):
    await w.send(json.dumps({"op": "send", "sid": sid, "cwd": CWD, "text": text}))
    seen, out = False, []
    while True:
        m = json.loads(await asyncio.wait_for(w.recv(), 240))
        if m["type"] != "event":
            continue
        ev = m["ev"]
        if ev["op"] == "add" and ev["item"]["kind"] in ("text", "result", "error", "note", "tool"):
            it = ev["item"]
            out.append((it["kind"], (it.get("text") or it.get("name") or it.get("subtype") or "")[:80]))
        if ev["op"] == "patch" and ev["set"].get("streaming") is False and ev["set"].get("text"):
            out.append(("text", ev["set"]["text"][:80]))
        if ev["op"] == "state":
            if ev["running"]:
                seen = True
            elif seen:
                return out


async def main():
    t = A.token()
    sid = A.call("POST", "/api/sessions", {"cwd": CWD}, t)["id"]
    t0 = time.time()
    caps = A.call("GET", f"/api/sessions/{sid}/caps?cwd={CWD}", None, t)
    print(f"новая сессия: {time.time() - t0:.1f} с | команд {len(caps['commands'])}, агентов {len(caps['agents'])}, MCP {len(caps['mcp'])}, контекст {caps['context']['percentage']}%")
    async with websockets.connect(f"ws://127.0.0.1:{PORT}/api/ws", additional_headers={"Origin": A.ORIGIN}) as w:
        await w.send(json.dumps({"op": "auth", "token": t}))
        await w.send(json.dumps({"op": "subscribe", "sid": sid, "cwd": CWD}))
        print("1)", await turn(w, sid, "Запомни слово: апельсин. Ответь одним словом: ок"))
        t0 = time.time()
        caps = A.call("GET", f"/api/sessions/{sid}/caps", None, t)
        print(f"живая сессия: {time.time() - t0:.1f} с | сообщения в контексте: {[c['tokens'] for c in caps['context']['categories'] if c['id'] == 'messages']}")
        print("2) /compact →", await turn(w, sid, "/compact"))
        print("3)", await turn(w, sid, "Какое слово я просил запомнить? Одним словом."))
    import claude_agent_sdk as sdk
    sdk.delete_session(sid, CWD)
    print("тестовая сессия удалена")

asyncio.run(main())
