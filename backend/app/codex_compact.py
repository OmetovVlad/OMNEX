"""Manual compaction through the installed Codex app-server protocol."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from collections import deque
from typing import Callable


def compact_thread(command: list[str], thread_id: str, cwd: str, prefs: dict,
                   on_process: Callable, timeout: float = 240, *, env: dict[str, str] | None = None) -> None:
    proc = subprocess.Popen(command + ["app-server", "--stdio"], cwd=cwd,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    on_process(proc)
    replies: queue.Queue = queue.Queue()
    pending: deque = deque()
    deadline = time.monotonic() + timeout

    def read() -> None:
        try:
            for line in proc.stdout:
                try:
                    replies.put(json.loads(line))
                except ValueError:
                    continue
        finally:
            replies.put(None)

    reader = threading.Thread(target=read, daemon=True)
    reader.start()

    def receive() -> dict:
        try:
            msg = replies.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError("Codex не завершил сжатие за отведённое время") from None
        if msg is None:
            raise RuntimeError("Codex завершился до подтверждения сжатия")
        # Compaction requires no interactive tool approvals.
        if "method" in msg and "id" in msg:
            send({"id": msg["id"], "error": {"code": -32601, "message": "Unsupported during compaction"}})
        return msg

    def send(msg: dict) -> None:
        proc.stdin.write((json.dumps(msg) + "\n").encode())
        proc.stdin.flush()

    def request(rid: int, method: str, params: dict) -> dict:
        send({"id": rid, "method": method, "params": params})
        while True:
            msg = receive()
            if msg.get("id") == rid and "method" not in msg:
                if "error" in msg:
                    raise RuntimeError((msg["error"] or {}).get("message") or "Ошибка Codex")
                return msg.get("result") or {}
            pending.append(msg)

    try:
        request(1, "initialize", {"clientInfo": {"name": "claude_web", "version": "1.0"}})
        send({"method": "initialized"})
        params = {"threadId": thread_id, "cwd": cwd, "excludeTurns": True,
                  "approvalPolicy": "never", "sandbox": {
                      "plan": "read-only", "bypassPermissions": "danger-full-access",
                  }.get(prefs["mode"], "workspace-write")}
        if prefs.get("model") and prefs["model"] != "default":
            params["model"] = prefs["model"]
        if prefs.get("effort"):
            params["config"] = {"model_reasoning_effort": prefs["effort"]}
        request(2, "thread/resume", params)
        pending.clear()  # Ignore replayed notifications from resuming history.
        request(3, "thread/compact/start", {"threadId": thread_id})
        compact_turn = None
        while True:
            msg = pending.popleft() if pending else receive()
            params = msg.get("params") or {}
            if params.get("threadId") != thread_id:
                continue
            method = msg.get("method")
            if method == "turn/started":
                compact_turn = (params.get("turn") or {}).get("id")
            elif method == "item/started" and (params.get("item") or {}).get("type") == "contextCompaction":
                compact_turn = params.get("turnId") or compact_turn
            elif method == "error" and not params.get("willRetry"):
                raise RuntimeError((params.get("error") or {}).get("message") or "Сжатие не удалось")
            elif method == "turn/completed":
                turn = params.get("turn") or {}
                if compact_turn is None or turn.get("id") != compact_turn:
                    continue
                if turn.get("status") != "completed":
                    raise RuntimeError((turn.get("error") or {}).get("message") or "Сжатие прервано")
                return
    finally:
        if proc.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
            else:
                proc.kill()
        proc.wait(timeout=5)
        reader.join(timeout=5)
        proc.stdin.close()
        proc.stdout.close()
        on_process(None)
