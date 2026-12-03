"""Open the WebApp's own browser profile for manual sign-in, without automation."""
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import auth
from app.config import load_config


def main():
    cfg = load_config()
    channel = os.getenv("WEBAPP_BROWSER_CHANNEL", "msedge")
    candidates = ([Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
                   Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Microsoft/Edge/Application/msedge.exe"]
                  if channel == "msedge" else
                  [Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe",
                   Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe"])
    if channel not in ("msedge", "chrome"):
        raise RuntimeError("Для ручного входа нужен канал msedge или chrome")
    executable = next((p for p in candidates if p.is_file()), None)
    if not executable:
        raise RuntimeError("Не найден установленный браузер")
    profile = (cfg.data_dir / "browser-profile").resolve()
    profile.mkdir(parents=True, exist_ok=True)
    marker = profile / ".manual-login"
    # Exclusive marker: a second launcher must not remove the first launcher's lock.
    try:
        with marker.open("x", encoding="ascii") as stream:
            stream.write(str(os.getpid()))
    except FileExistsError:
        raise RuntimeError("Режим входа уже открыт. Закройте ранее открытое окно и его программу запуска. "
                           "Если программа была аварийно завершена, после закрытия окна удалите backend/data/browser-profile/.manual-login.") from None
    try:
        token = auth.make_token(cfg.secret_key, cfg.auth_user, 120)
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        if cfg.allowed_origins:
            headers["Origin"] = sorted(cfg.allowed_origins)[0]
        check = urllib.request.Request(f"http://127.0.0.1:{cfg.port}/api/browser", headers=headers)
        with urllib.request.urlopen(check, timeout=10) as response:
            if "local_login" not in json.load(response):
                raise RuntimeError("Сервер WebApp ещё не обновлён. Дождитесь его перезапуска и запустите этот файл снова.")
        req = urllib.request.Request(f"http://127.0.0.1:{cfg.port}/api/browser/stop", b"{}", headers, method="POST")
        with urllib.request.urlopen(req, timeout=40) as response:
            if not json.load(response).get("ok"):
                raise RuntimeError("WebApp не подтвердил остановку браузера")
        # The live browser saved a cookie cache before stopping. It must not overwrite
        # the newer cookies created by the subsequent manual sign-in.
        cache = profile / "webapp-cookies.json"
        if cache.exists():
            cache.replace(profile / "webapp-cookies.before-manual-login.json")
        print("Открывается обычное окно с профилем WEBAPP (отдельно от личного Edge).", flush=True)
        print("Войдите на нужные сайты. Затем закройте ВСЕ окна этого отдельного браузера.", flush=True)
        print("После закрытия вернитесь в WebApp → Браузер → Запустить браузер / Повторить.", flush=True)
        process = subprocess.Popen([str(executable), f"--user-data-dir={profile}", "--profile-directory=Default",
                                    "--no-first-run", "--restore-last-session", "https://accounts.google.com/"])
        while True:
            try:
                process.wait()
                break
            except KeyboardInterrupt:
                print("Сначала закройте окна отдельного браузера, чтобы освободить профиль.", flush=True)
        print("Окно закрыто. Можно возобновить трансляцию в WebApp.", flush=True)
    finally:
        marker.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        sys.exit(1)
