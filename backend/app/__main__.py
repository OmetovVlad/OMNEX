import logging
import sys

if sys.version_info < (3, 12):
    raise SystemExit(f"Нужен Python 3.12 или новее, сейчас {sys.version.split()[0]}")

# До импорта зависимостей: после обновления могут понадобиться новые Python-пакеты.
from .updater import finish_pending  # noqa: E402

finish_pending()

from logging.handlers import RotatingFileHandler  # noqa: E402

import uvicorn  # noqa: E402

from .config import ROOT, load_config


def main() -> None:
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
    main()
