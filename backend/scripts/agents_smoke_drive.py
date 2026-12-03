"""Сценарий для agents_smoke_server.py: субагент + фоновая команда, остановка, лента.

    .venv/Scripts/python.exe scripts/agents_smoke_drive.py claude
    .venv/Scripts/python.exe scripts/agents_smoke_drive.py codex
"""
import asyncio
import json
import sys
import time
import urllib.request

import websockets

BASE = "http://127.0.0.1:8795"
ORIGIN = "http://127.0.0.1:8795"

PROMPTS = {
    "claude": (
        "Do exactly this, nothing else:\n"
        "1. Start the shell command `ping -n 40 127.0.0.1` with the Bash tool using run_in_background=true.\n"
        "2. Use the Agent tool (subagent_type general-purpose, foreground) with the task: "
        "'Read notes.txt in the current folder and reply with the number of lines only.'\n"
        "3. Reply with the subagent's answer in one short sentence and end your turn. Do not wait for the ping command."
    ),
    "codex": (
        'Use the spawn_agent tool to start exactly one sub-agent with task name "counter" whose task is: '
        "read notes.txt in the current folder and reply with the number of lines only. "
        "Wait for it to finish, then reply with what it said. Do not run any commands yourself."
    ),
}


def http(method, path, body=None, tok=None):
    headers = {"Content-Type": "application/json", "Origin": ORIGIN}
    if tok:
        headers["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(BASE + path, json.dumps(body).encode() if body is not None else None, headers, method=method)
    try:
        return json.loads(urllib.request.urlopen(req, timeout=120).read())
    except urllib.error.HTTPError as e:
        return {"HTTP": e.code, **json.loads(e.read() or b"{}")}


async def main(engine: str):
    info = http("GET", "/test-token")
    tok, project = info["token"], info["project"]
    sid = http("POST", "/api/sessions", {"cwd": project, "engine": engine}, tok)["id"]
    print("chat", sid)
    nodes, sub_items, done = {}, [], False
    async with websockets.connect(BASE.replace("http", "ws") + "/api/ws", origin=ORIGIN, max_size=2**25) as ws:
        await ws.send(json.dumps({"op": "auth", "token": tok}))
        await ws.send(json.dumps({"op": "subscribe", "sid": sid}))
        await ws.send(json.dumps({"op": "send", "sid": sid, "text": PROMPTS[engine]}))
        started = time.time()
        running_seen = False
        while time.time() - started < 400:
            try:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 5))
            except asyncio.TimeoutError:
                continue
            t = msg.get("type")
            if t == "agents":
                for n in msg.get("nodes", []):
                    old = nodes.get(n["id"], {})
                    if old.get("status") != n["status"] or old.get("action") != n["action"]:
                        print(f"  node {n['kind']:5} {n['name'][:20]:20} {n['status']:9} can_stop={n['can_stop']} "
                              f"task={n['task_id']} tool={str(n['tool_use_id'])[:24]} · {n['action']} {n['detail'][:40]}")
                    nodes[n["id"]] = n
            elif t == "agent_item":
                sub_items.append(msg)
                if msg["op"] == "add":
                    it = msg["item"]
                    print(f"  sub-item {it['kind']} {it.get('name', '')} {str(it.get('text', ''))[:50]!r}")
            elif t == "event":
                ev = msg["ev"]
                if ev["op"] == "state":
                    if ev.get("running"):
                        running_seen = True
                    elif running_seen:
                        done = True
                        break
                elif ev["op"] == "add" and ev["item"]["kind"] in ("text", "error", "result"):
                    print("  main", ev["item"]["kind"], str(ev["item"].get("text", ""))[:100])
                elif ev["op"] == "add" and ev["item"]["kind"] == "tool":
                    print("  main tool", ev["item"]["name"], ev["item"]["id"][-30:])
            elif t == "error":
                print("  ERROR", msg)
        print("turn done:", done, "nodes:", len(nodes), "sub items:", len(sub_items))
        await asyncio.sleep(2)
        snap = http("GET", f"/api/sessions/{sid}/agents", tok=tok)
        for n in snap["nodes"]:
            print("  snapshot", n["kind"], n["name"], n["status"], "can_stop", n["can_stop"], "items", n["items"])
            feed = http("GET", f"/api/sessions/{sid}/agents/{n['id']}/items", tok=tok)
            print("    feed:", [(i["kind"], i.get("name") or str(i.get("text", ""))[:30]) for i in feed.get("items", [])][:12])
        shells = [n for n in snap["nodes"] if n["kind"] == "shell" and n["status"] == "running"]
        for n in shells:
            print("  stop", n["id"], http("POST", f"/api/sessions/{sid}/agents/{n['id']}/stop", tok=tok))
            deadline = time.time() + 20
            while time.time() < deadline:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
                except asyncio.TimeoutError:
                    continue
                if msg.get("type") == "agents":
                    for m in msg.get("nodes", []):
                        if m["id"] == n["id"]:
                            print("    ->", m["status"], m["action"])
                            if m["status"] in ("stopped", "completed", "failed"):
                                deadline = 0
    print("OK" if done and nodes else "FAILED")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "claude"))
