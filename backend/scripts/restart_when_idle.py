"""Перезапускает бэкенд, когда Claude закончит текущий ответ в указанной сессии.

Нужен, когда правки делаются из WebApp: перезапуск посреди ответа обрывает живой поток.
    python scripts/restart_when_idle.py <путь к .jsonl сессии>
"""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
transcript = Path(sys.argv[1])
log = open(ROOT / "restart.log", "a", encoding="utf-8-sig")


def turn_finished() -> bool:
    # последний ответ ассистента завершён (end_turn), и после него нет нового сообщения пользователя
    with transcript.open("rb") as f:
        f.seek(max(0, transcript.stat().st_size - 200_000))
        lines = f.read().decode("utf-8", "ignore").splitlines()[1:]
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "user":
            return False
        if e.get("type") == "assistant":
            return (e.get("message") or {}).get("stop_reason") == "end_turn"
    return False


start = time.time()
while time.time() - start < 1800:
    time.sleep(3)
    if time.time() - transcript.stat().st_mtime > 8 and turn_finished():
        break
else:
    print("тайм-аут ожидания, перезапуск отменён", file=log, flush=True)
    sys.exit(1)

MODE = sys.argv[2] if len(sys.argv) > 2 else "restart"
KILL = (
    "Get-CimInstance Win32_Process | Where-Object { "
    "($_.Name -eq 'python.exe' -and $_.CommandLine -like '*-m app*' -and $_.CommandLine -notlike '*restart_when_idle*' -and "
    "($_.ExecutablePath -like '*claude-web*' -or $_.CommandLine -like '*claude-web*'))"
    + (" -or $_.Name -eq 'cloudflared.exe'" if MODE == "switchover" else "") +
    " } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
)


def supervisor_alive() -> bool:
    import socket
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 8786))
        return False
    except OSError:
        return True
    finally:
        s.close()


subprocess.run(["powershell", "-NoProfile", "-Command", KILL], check=False)
time.sleep(1.5)
if MODE == "switchover":
    # супервизор из Планировщика: поднимет туннель и бэкенд вне процессов Claude Desktop
    subprocess.run(["schtasks", "/Run", "/TN", "ClaudeWebRun"], check=False)
    print(time.strftime("%H:%M:%S"), "переключено на супервизор", file=log, flush=True)
elif not supervisor_alive():
    subprocess.Popen([str(ROOT / ".venv" / "Scripts" / "python.exe"), "-m", "app"], cwd=ROOT,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(time.strftime("%H:%M:%S"), "бэкенд перезапущен", file=log, flush=True)
else:
    print(time.strftime("%H:%M:%S"), "бэкенд остановлен, супервизор поднимет его сам", file=log, flush=True)
