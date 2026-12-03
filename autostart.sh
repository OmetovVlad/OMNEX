#!/usr/bin/env bash
# Автозапуск OMNEX при входе в систему: systemd --user на Linux, launchd на macOS.
# Запускает scripts/supervisor.py: он держит бэкенд и, если нужно, туннель (EXPOSURE_MODE в backend/.env).
#
#   ./autostart.sh install     — включить автозапуск и запустить сейчас
#   ./autostart.sh uninstall   — выключить и остановить
#   ./autostart.sh status      — состояние
set -euo pipefail

cd "$(dirname "$0")"
BACKEND="$(pwd)/backend"
PYTHON="$BACKEND/.venv/bin/python"
NAME="omnex"
LABEL="com.omnex.supervisor"

[ -x "$PYTHON" ] || { echo "Сначала выполните ./install.sh" >&2; exit 1; }
# PATH текущей оболочки: у служб он урезан, а claude, codex, node и cloudflared должны находиться.
SERVICE_PATH="$PATH"

xml_escape() { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' <<<"$1"; }

linux_unit() { echo "$HOME/.config/systemd/user/$NAME.service"; }
mac_plist() { echo "$HOME/Library/LaunchAgents/$LABEL.plist"; }

install_linux() {
    command -v systemctl >/dev/null 2>&1 || { echo "Нет systemd: запускайте ./run.sh вручную или через ваш менеджер служб." >&2; exit 1; }
    local unit
    unit="$(linux_unit)"
    mkdir -p "$(dirname "$unit")"
    cat >"$unit" <<EOF
[Unit]
Description=OMNEX — веб-интерфейс для Claude Code и Codex
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$BACKEND
Environment="PATH=$SERVICE_PATH"
Environment=PYTHONUTF8=1
ExecStart="$PYTHON" "$BACKEND/scripts/supervisor.py"
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable "$NAME.service"
    systemctl --user restart "$NAME.service"  # применить новые настройки, если служба уже работала
    echo "Автозапуск включён: $unit"
    echo "Логи: journalctl --user -u $NAME -f   и   backend/supervisor.log"
    if command -v loginctl >/dev/null 2>&1 && [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != "yes" ]; then
        echo "Чтобы OMNEX работал и без входа в систему (например, на сервере): sudo loginctl enable-linger $USER"
    fi
}

uninstall_linux() {
    systemctl --user disable --now "$NAME.service" 2>/dev/null || true
    rm -f "$(linux_unit)"
    systemctl --user daemon-reload
    echo "Автозапуск выключен."
}

install_mac() {
    local plist domain
    plist="$(mac_plist)"
    domain="gui/$(id -u)"
    mkdir -p "$(dirname "$plist")"
    cat >"$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$(xml_escape "$PYTHON")</string>
        <string>$(xml_escape "$BACKEND/scripts/supervisor.py")</string>
    </array>
    <key>WorkingDirectory</key><string>$(xml_escape "$BACKEND")</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key><string>$(xml_escape "$SERVICE_PATH")</string>
        <key>PYTHONUTF8</key><string>1</string>
        <key>LANG</key><string>en_US.UTF-8</string>
    </dict>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
    <key>StandardOutPath</key><string>$(xml_escape "$BACKEND/supervisor.out.log")</string>
    <key>StandardErrorPath</key><string>$(xml_escape "$BACKEND/supervisor.out.log")</string>
</dict>
</plist>
EOF
    launchctl bootout "$domain/$LABEL" 2>/dev/null || true
    launchctl bootstrap "$domain" "$plist"
    echo "Автозапуск включён: $plist"
    echo "Логи: backend/supervisor.log и backend/supervisor.out.log"
    echo "macOS может спросить разрешение на доступ Python к папкам Документы/Рабочий стол — разрешите."
}

uninstall_mac() {
    launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
    rm -f "$(mac_plist)"
    echo "Автозапуск выключен."
}

status() {
    case "$(uname -s)" in
        Darwin) launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | grep -E '^[[:space:]]*(state|pid|last exit code)' || echo "Не установлен." ;;
        *) systemctl --user status "$NAME.service" --no-pager || true ;;
    esac
}

case "${1:-}" in
    install) if [ "$(uname -s)" = "Darwin" ]; then install_mac; else install_linux; fi ;;
    uninstall) if [ "$(uname -s)" = "Darwin" ]; then uninstall_mac; else uninstall_linux; fi ;;
    status) status ;;
    *) echo "Использование: $0 install | uninstall | status" >&2; exit 2 ;;
esac
