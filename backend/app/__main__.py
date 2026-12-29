import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

if sys.version_info < (3, 12):
    raise SystemExit(f"Нужен Python 3.12 или новее, сейчас {sys.version.split()[0]}")

def main(*, configured_quick_tunnel: bool = False) -> None:
    if configured_quick_tunnel:
        from dotenv import dotenv_values

        env_path = Path(__file__).resolve().parents[1] / ".env"
        mode = (dotenv_values(env_path, encoding="utf-8").get("EXPOSURE_MODE") or "").strip()
        if mode == "quick-tunnel":
            from scripts.supervisor import run

            run()
            return

    # До импорта зависимостей: после обновления могут понадобиться новые Python-пакеты.
    from .services.updater import finish_pending

    finish_pending()
    import uvicorn

    from .config import ROOT, load_config
    cfg = load_config()
    handlers: list[logging.Handler] = [
        logging.StreamHandler(sys.stdout),
        RotatingFileHandler(ROOT / "backend.log", maxBytes=5_000_000, backupCount=2, encoding="utf-8-sig"),
    ]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers)
    # Без reload: на Windows ему нужен Selector-цикл, а SDK запускает CLI подпроцессом (нужен Proactor).
    uvicorn.run("app.main:app", host=cfg.host, port=cfg.port, log_config=None, proxy_headers=False,
                ws_ping_interval=20, ws_ping_timeout=30, ws_max_size=32 * 1024 * 1024)


if __name__ == "__main__":
    main(configured_quick_tunnel="--configured-quick-tunnel" in sys.argv[1:])
