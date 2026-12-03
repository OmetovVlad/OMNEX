"""Живая проверка воркера Codex поверх app-server (тратит немного лимита подписки Codex).

Запуск:  backend/.venv/Scripts/python.exe backend/scripts/test_codex_app.py [a b c d e f g x]
  a — простой ход, b — продолжение треда и сжатие, c — остановка хода, d — запрос разрешения (allow/deny),
  e — субагент: живая лента дочернего треда и stop_agent, f — падение app-server посреди хода,
  g — app-server не запускается, x — старый путь codex exec.
Без аргументов — все проверки. Рабочая папка — %TEMP%\\cxapp-test, effort low.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.accounts import system_account  # noqa: E402
from app.agents import Registry  # noqa: E402
from app.codex import CodexWorker, Store  # noqa: E402
from app.codex_app import CodexAppWorker, make_codex_worker  # noqa: E402

WORK = Path(tempfile.gettempdir()) / "cxapp-test"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""), flush=True)


class FakeMgr:
    def __init__(self, data_dir: Path):
        self.cfg = SimpleNamespace(data_dir=data_dir, idle_timeout=900)
        self.codex = Store(data_dir)
        self.prefs_data: dict[str, dict] = {}
        self.prefs = SimpleNamespace(get=lambda sid: self.prefs_data[sid])
        self.accounts = SimpleNamespace(prepare=lambda _: None)
        self.codex_limits = SimpleNamespace(invalidate=lambda _: None)
        self.workers: dict = {}
        self.events: list[dict] = []
        self.hooks = None
        self.conversations = None
        self.activity = None
        self.agents = Registry(self, data_dir / "agents")

    def account_for(self, sid, engine):
        return system_account("codex")

    def publish(self, sid, msg):
        self.events.append(msg)

    def publish_all(self, msg):
        self.events.append(msg)

    def _publish(self, sid, msg):
        self.events.append(msg)

    def worker_done(self, worker):
        self.workers.pop(worker.sid, None)

    def engine_of(self, sid):
        return "codex"


async def until(cond, timeout: float, step: float = 0.2) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        await asyncio.sleep(step)
    return bool(cond())


def kinds(worker, start: int = 0) -> list[str]:
    return [i["kind"] for i in worker.items[start:]]


async def turn(worker, text: str, timeout: float = 240) -> int:
    """Отправляет сообщение и ждёт конца хода. Возвращает индекс первого элемента хода."""
    start = len(worker.items)
    worker.send(text, [])
    await until(lambda: worker.busy, 10, 0.05)
    await until(lambda: not worker.busy and worker.queue.empty(), timeout)
    return start


def new_worker(mgr: FakeMgr, sid: str, mode: str, cls=None):
    folder = WORK / sid
    folder.mkdir(parents=True, exist_ok=True)
    data = mgr.codex.create(sid, str(folder))
    mgr.prefs_data[sid] = {"model": None, "effort": "low", "mode": mode}
    worker = (cls or make_codex_worker)(mgr, sid, data)
    mgr.workers[sid] = worker
    return worker


async def close(worker) -> None:
    worker.queue.put_nowait(None)
    try:
        await asyncio.wait_for(worker.task, 30)
    except asyncio.TimeoutError:
        worker.task.cancel()


async def test_basic(mgr: FakeMgr) -> None:
    w = new_worker(mgr, "basic", "bypassPermissions")
    check("a: фабрика даёт CodexAppWorker", isinstance(w, CodexAppWorker), type(w).__name__)
    start = await turn(w, "Reply with the single word OK. Do not use any tools.")
    texts = [i.get("text", "") for i in w.items[start:] if i["kind"] == "text"]
    check("a: текст пришёл", any("OK" in t for t in texts), repr(texts))
    check("a: result добавлен", "result" in kinds(w, start), repr(kinds(w, start)))
    thread = w.data.get("thread")
    saved = (mgr.codex.get("basic") or {}).get("thread")
    check("a: тред сохранён", bool(thread) and saved == thread, f"{thread} / {saved}")
    check("a: размер контекста известен", bool(w.context), str(w.context))
    pid = w.server.proc.pid if w.server else None
    start = await turn(w, "What single word did you reply with last time? Reply with that word followed by -AGAIN, nothing else.")
    texts = [i.get("text", "") for i in w.items[start:] if i["kind"] == "text"]
    check("b: продолжение треда", any("OK-AGAIN" in t.replace(" ", "") for t in texts), repr(texts))
    check("b: тот же тред и процесс", w.data.get("thread") == thread and w.server and w.server.proc.pid == pid)
    check("b: result добавлен", "result" in kinds(w, start))
    mark = len(mgr.events)
    start = await turn(w, "Count from 1 to 40 in English words, separated by spaces. Do not use any tools.")
    deltas = [e for e in mgr.events[mark:] if e.get("type") == "event" and e["ev"].get("op") == "delta"]
    text = next((i for i in w.items[start:] if i["kind"] == "text"), {})
    check("a: текст шёл потоком (op delta)", len(deltas) > 1 and "forty" in text.get("text", "").lower()
          and not text.get("streaming"), f"{len(deltas)} дельт")
    start = len(w.items)
    w.compact()
    await until(lambda: w.busy, 10, 0.05)
    await until(lambda: not w.busy, 240)
    notes = [i.get("text", "") for i in w.items[start:] if i["kind"] == "note"]
    check("b: сжатие через thread/compact/start", any("сжат" in t for t in notes) and "error" not in kinds(w, start),
          repr([(i["kind"], (i.get("text") or "")[:60]) for i in w.items[start:]]))
    proc = w.server.proc if w.server else None
    await close(w)
    check("a/b: процесс app-server остановлен с воркером", w.server is None and (proc is None or proc.poll() is not None))


async def test_stop(mgr: FakeMgr) -> None:
    w = new_worker(mgr, "stop", "bypassPermissions")
    start = len(w.items)
    w.send("Run the shell command `ping -n 60 127.0.0.1` and wait for it to finish, then reply DONE.", [])
    got = await until(lambda: any(i["kind"] == "tool" and i.get("name") == "Shell" for i in w.items[start:]), 120)
    check("c: команда запущена", got)
    await asyncio.sleep(2)
    t0 = time.monotonic()
    await w.stop()
    ended = await until(lambda: not w.busy, 30)
    check("c: ход завершился после стопа", ended, f"{time.monotonic() - t0:.1f} с")
    check("c: в ленте «Остановлено пользователем»",
          any(i["kind"] == "error" and "Остановлено" in i.get("text", "") for i in w.items[start:]))
    check("c: нет result после стопа", "result" not in kinds(w, start), repr(kinds(w, start)))
    # Следующий ход в том же процессе работает
    start = await turn(w, "Reply with the single word NEXT. Do not use any tools.")
    check("c: после стопа следующий ход работает",
          any("NEXT" in i.get("text", "") for i in w.items[start:] if i["kind"] == "text"), repr(kinds(w, start)))
    await close(w)


async def _permission(w, start: int, timeout: float = 120) -> dict | None:
    await until(lambda: any(i["kind"] == "permission" and i.get("state") == "pending" for i in w.items[start:])
                or not w.busy, timeout)
    return next((i for i in w.items[start:] if i["kind"] == "permission" and i.get("state") == "pending"), None)


async def test_permissions(mgr: FakeMgr) -> None:
    w = new_worker(mgr, "perm", "default")
    folder = Path(w.cwd)
    for choice, name in (("allow", "allowed.txt"), ("deny", "denied.txt")):
        start = len(w.items)
        w.send(f"Create an empty file named {name} in the current directory using a single shell command "
               f"(for example: New-Item -ItemType File {name}). Do not use apply_patch. "
               f"If the command is declined, do not retry; just reply DECLINED.", [])
        await until(lambda: w.busy, 10, 0.05)
        perm = await _permission(w, start)
        check(f"d/{choice}: пришёл запрос разрешения", perm is not None,
              repr([(i["kind"], i.get("name") or i.get("text", "")[:60]) for i in w.items[start:]]))
        if perm is None:
            await until(lambda: not w.busy, 120)
            continue
        check(f"d/{choice}: карточка в формате permission",
              all(k in perm for k in ("token", "tool", "input", "title", "can_always", "state")), perm.get("tool"))
        print("   запрос:", perm.get("tool"), perm.get("input"), perm.get("reason"), flush=True)
        ok = w.resolve(perm["token"], choice, None, None)
        check(f"d/{choice}: resolve принят", ok)
        # Codex может спросить ещё раз (другая команда) — отвечаем так же
        while True:
            more = await _permission(w, start, 180)
            if more is None:
                break
            w.resolve(more["token"], choice, None, None)
        await until(lambda: not w.busy, 120)
        exists = (folder / name).exists()
        if choice == "allow":
            check("d/allow: команда выполнена", exists)
        else:
            check("d/deny: команда не выполнена", not exists)
        check(f"d/{choice}: состояние карточки", perm.get("state") == {"allow": "allowed", "deny": "denied"}[choice],
              str(perm.get("state")))
    await close(w)


async def test_subagent(mgr: FakeMgr) -> None:
    w = new_worker(mgr, "sub", "bypassPermissions")
    reg = mgr.agents
    start = len(w.items)
    w.send('Use the spawn_agent tool to start exactly one sub-agent with task name "probe" whose task is: '
           'run the shell command "ping -n 40 127.0.0.1" and then reply PONG. '
           'Do not wait for it more than needed. Do not run any commands yourself.', [])
    node = None

    def running_child():
        nonlocal node
        for n in reg.active("sub"):
            items = reg.items.get(("sub", n["id"])) or []
            if n.get("can_stop") and any(i.get("kind") == "tool" and i.get("name") == "Shell" for i in items):
                node = n
                return True
        return False

    got = await until(running_child, 180)
    check("e: узел субагента создан, can_stop", got, repr([(n["id"][:8], n.get("status"), n.get("can_stop")) for n in reg.list("sub")]))
    if node is None:
        await w.stop()
        await until(lambda: not w.busy, 60)
        await close(w)
        return
    live = reg.items.get(("sub", node["id"])) or []
    check("e: живая лента дочернего треда", len(live) >= 1, repr([(i["kind"], i.get("name")) for i in live]))
    # Имя — из agent_path («probe»), а трекер rollout потом ставит прозвище Codex (например, «Hume»).
    check("e: имя и карточка Agent", bool(node.get("name")) and node.get("tool_use_id") in w.index,
          f"{node.get('name')} / {node.get('tool_use_id')}")
    await asyncio.sleep(2)
    await w.stop_agent(node)
    stopped = await until(lambda: node["id"] not in w.child_turns, 30)
    check("e: stop_agent прервал ход субагента", stopped and reg.get("sub", node["id"])["status"] in ("stopped", "completed"),
          str(reg.get("sub", node["id"]).get("status")))
    # Основной агент может перезапустить субагента — дадим ходу закончиться, иначе остановим.
    if not await until(lambda: not w.busy, 90):
        await w.stop()
        await until(lambda: not w.busy, 30)
    check("e: ход завершился", not w.busy)
    print("   лента:", [(i["kind"], i.get("name") or (i.get("text") or "")[:50]) for i in w.items[start:]], flush=True)
    print("   субагент:", [(i["kind"], i.get("name") or (i.get("text") or "")[:50])
                          for i in reg.items.get(("sub", node["id"])) or []], reg.get("sub", node["id"]).get("status"), flush=True)
    await close(w)
    check("e: после закрытия субагенты не числятся активными", not reg.active("sub"),
          repr([(n["id"][:8], n.get("status")) for n in reg.active("sub")]))


async def test_crash(mgr: FakeMgr) -> None:
    from app.accounts import kill_process
    w = new_worker(mgr, "crash", "bypassPermissions")
    start = len(w.items)
    w.send("Run the shell command `ping -n 60 127.0.0.1` and wait for it to finish, then reply DONE.", [])
    got = await until(lambda: any(i["kind"] == "tool" and i.get("name") == "Shell" for i in w.items[start:]), 120)
    check("f: команда запущена", got)
    kill_process(w.server.proc.pid)
    ended = await until(lambda: not w.busy, 30)
    errors = [i.get("text", "") for i in w.items[start:] if i["kind"] == "error"]
    check("f: падение app-server завершает ход с ошибкой", ended and any("app-server" in t for t in errors), repr(errors))
    start = await turn(w, "Reply with the single word ALIVE. Do not use any tools.")
    check("f: после падения процесс перезапущен, тред продолжен",
          any("ALIVE" in i.get("text", "") for i in w.items[start:] if i["kind"] == "text"), repr(kinds(w, start)))
    await close(w)


async def test_spawn_failure(mgr: FakeMgr) -> None:
    from unittest.mock import patch
    w = new_worker(mgr, "nospawn", "bypassPermissions")
    with patch("app.codex_app._codex_cmd", lambda account: [str(WORK / "no-such-codex.exe")]):
        start = await turn(w, "hello", 30)
    errors = [i.get("text", "") for i in w.items[start:] if i["kind"] == "error"]
    check("g: app-server не запустился — внятная ошибка", any("Не удалось запустить Codex app-server" in t for t in errors)
          and not w.busy, repr(errors))
    await close(w)


async def test_exec(mgr: FakeMgr) -> None:
    os.environ["CODEX_TRANSPORT"] = "exec"
    try:
        w = new_worker(mgr, "exec", "bypassPermissions")
    finally:
        os.environ.pop("CODEX_TRANSPORT", None)
    check("x: CODEX_TRANSPORT=exec даёт CodexWorker", type(w) is CodexWorker, type(w).__name__)
    start = await turn(w, "Reply with the single word OK. Do not use any tools.")
    texts = [i.get("text", "") for i in w.items[start:] if i["kind"] == "text"]
    check("x: exec-ход работает", any("OK" in t for t in texts) and "result" in kinds(w, start), repr(kinds(w, start)))
    await close(w)


async def main(which: str) -> None:
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True, exist_ok=True)
    data_dir = WORK / "_data"
    data_dir.mkdir()
    mgr = FakeMgr(data_dir)
    tests = {"a": test_basic, "c": test_stop, "d": test_permissions, "e": test_subagent, "f": test_crash,
             "g": test_spawn_failure, "x": test_exec}
    for key, fn in tests.items():
        if key in which or (key == "a" and "b" in which):
            print(f"--- {fn.__name__}", flush=True)
            try:
                await fn(mgr)
            except Exception as e:
                import traceback
                traceback.print_exc()
                check(f"{key}: без исключений", False, f"{type(e).__name__}: {e}")
    failed = [r for r in results if not r[1]]
    print(f"\nИтого: {len(results) - len(failed)} из {len(results)} проверок прошли", flush=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    asyncio.run(main("".join(sys.argv[1:]) or "abcdefgx"))
