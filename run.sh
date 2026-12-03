#!/usr/bin/env bash
# Запуск OMNEX на macOS и Linux в текущем терминале (Ctrl+C — остановить).
set -euo pipefail
cd "$(dirname "$0")/backend"
[ -x .venv/bin/python ] || { echo "Сначала выполните ./install.sh" >&2; exit 1; }
export PYTHONUTF8=1
exec .venv/bin/python -m app --configured-quick-tunnel
