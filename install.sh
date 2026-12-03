#!/usr/bin/env bash
# Установка OMNEX на macOS и Linux.
# Ставит недостающее (Python 3.12+, Node.js 20+, Git, curl, ssh) через brew/apt/dnf/pacman/zypper,
# готовит окружение Python и запускает мастер, который задаёт вопросы и настраивает всё остальное.
# Повторный запуск безопасен: можно перенастроить что угодно.
set -euo pipefail

cd "$(dirname "$0")"
ROOT="$(pwd)"
OS="$(uname -s)"

say() { printf '\n\033[1;36m%s\033[0m\n' "$*"; }
note() { printf '  %s\n' "$*"; }
fail() { printf '\n\033[31mОшибка:\033[0m %s\n' "$*" >&2; exit 1; }

ask_yes() {
    local answer
    printf '  \033[1m?\033[0m %s [Д/н]: ' "$1"
    read -r answer || answer=""
    case "$answer" in н|Н|нет|Нет|n|N|no|No) return 1 ;; *) return 0 ;; esac  # без ${,,}: на macOS bash 3.2
}

SUDO=""
if [ "$(id -u)" != 0 ]; then SUDO="sudo"; fi
PM=""
if [ "$OS" = Darwin ]; then
    PM=brew
elif command -v apt-get >/dev/null; then PM=apt
elif command -v dnf >/dev/null; then PM=dnf
elif command -v pacman >/dev/null; then PM=pacman
elif command -v zypper >/dev/null; then PM=zypper
fi

APT_UPDATED=0
pkg_install() {
    case "$PM" in
        brew) brew install "$@" ;;
        apt)
            if [ "$APT_UPDATED" = 0 ]; then $SUDO apt-get update -qq; APT_UPDATED=1; fi
            $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$@" ;;
        dnf) $SUDO dnf install -y -q "$@" ;;
        pacman) $SUDO pacman -S --needed --noconfirm "$@" ;;
        zypper) $SUDO zypper --non-interactive install "$@" ;;
        *) return 1 ;;
    esac
}

find_python() {
    local candidate
    for candidate in python3.13 python3.12 python3 python "$HOME/.local/bin/python3.13"; do
        if command -v "$candidate" >/dev/null 2>&1 &&
            "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
            command -v "$candidate"
            return 0
        fi
    done
    return 1
}

node_ok() {
    command -v node >/dev/null 2>&1 && [ "$(node -p 'process.versions.node.split(".")[0]')" -ge 20 ]
}

# Node.js из официального архива в папку пользователя — если менеджер пакетов даёт старую версию.
install_node_archive() {
    local arch version dir
    case "$(uname -m)" in x86_64) arch=x64 ;; aarch64|arm64) arch=arm64 ;; *) return 1 ;; esac
    version="$(curl -fsSL https://nodejs.org/dist/index.json | grep -o '"version":"v22[^"]*"' | head -1 | cut -d'"' -f4)"
    [ -n "$version" ] || return 1
    dir="$HOME/.local/share/omnex/node"
    rm -rf "$dir" && mkdir -p "$dir"
    curl -fsSL "https://nodejs.org/dist/$version/node-$version-linux-$arch.tar.xz" | tar -xJ -C "$dir" --strip-components=1
    mkdir -p "$HOME/.local/bin"
    ln -sf "$dir/bin/node" "$dir/bin/npm" "$dir/bin/npx" "$HOME/.local/bin/"
    export PATH="$HOME/.local/bin:$PATH"
}

say "Установка OMNEX"
[ "$OS" = Darwin ] || [ "$OS" = Linux ] || fail "Этот установщик для macOS и Linux. На Windows запустите install.cmd"
[ -n "$PM" ] || fail "Не найден менеджер пакетов (brew, apt, dnf, pacman или zypper)"
export PATH="$HOME/.local/bin:$PATH"

# --- что уже есть ---
MISSING=()
if [ "$OS" = Darwin ] && ! command -v brew >/dev/null 2>&1; then
    for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$("$b" shellenv)"; done
    command -v brew >/dev/null 2>&1 || MISSING+=("Homebrew")
fi
command -v curl >/dev/null 2>&1 || MISSING+=("curl")
PYTHON="$(find_python || true)"; [ -n "$PYTHON" ] || MISSING+=("Python 3.12+")
node_ok || MISSING+=("Node.js 20+")
command -v git >/dev/null 2>&1 || MISSING+=("Git")
command -v ssh >/dev/null 2>&1 || MISSING+=("OpenSSH")

if [ ${#MISSING[@]} -gt 0 ]; then
    note "Не хватает: ${MISSING[*]}"
    [ "$PM" = brew ] || [ -z "$SUDO" ] || note "Понадобится пароль sudo."
    ask_yes "Установить?" || fail "Без них OMNEX не заработает"

    if [ "$OS" = Darwin ] && ! command -v brew >/dev/null 2>&1; then
        say "Homebrew"
        /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
        for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && eval "$("$b" shellenv)"; done
    fi
    command -v curl >/dev/null 2>&1 || pkg_install curl ca-certificates || pkg_install curl
    command -v git >/dev/null 2>&1 || { say "Git"; pkg_install git; }
    if ! command -v ssh >/dev/null 2>&1; then
        say "OpenSSH"
        case "$PM" in apt) pkg_install openssh-client ;; dnf|zypper) pkg_install openssh-clients || pkg_install openssh ;; *) pkg_install openssh ;; esac
    fi

    if [ -z "$PYTHON" ]; then
        say "Python"
        case "$PM" in
            brew) pkg_install python@3.13 ;;
            apt) pkg_install python3.12 python3.12-venv || true ;;
            dnf) pkg_install python3.13 || pkg_install python3.12 || true ;;
            pacman) pkg_install python ;;
            zypper) pkg_install python313 || pkg_install python312 || true ;;
        esac
        PYTHON="$(find_python || true)"
        if [ -z "$PYTHON" ]; then
            note "В репозитории системы нет Python 3.12+ — ставлю его через uv в папку пользователя."
            curl -LsSf https://astral.sh/uv/install.sh | sh
            "$HOME/.local/bin/uv" python install 3.13
            PYTHON="$("$HOME/.local/bin/uv" python find 3.13)"
        fi
    fi

    if ! node_ok; then
        say "Node.js"
        case "$PM" in
            brew) pkg_install node ;;
            apt)
                if curl -fsSL https://deb.nodesource.com/setup_22.x -o /tmp/omnex-nodesource.sh; then
                    $SUDO bash /tmp/omnex-nodesource.sh >/dev/null && pkg_install nodejs || true
                    rm -f /tmp/omnex-nodesource.sh
                fi ;;
            dnf) pkg_install nodejs npm || true ;;
            pacman) pkg_install nodejs npm ;;
            zypper) pkg_install nodejs22 npm22 || true ;;
        esac
        node_ok || install_node_archive || true
    fi
fi

[ -n "$PYTHON" ] || fail "Python 3.12+ не установился"
node_ok || fail "Node.js 20+ не установился"
note "Python: $("$PYTHON" --version 2>&1)   Node.js: $(node --version)   Git: $(git --version | cut -d' ' -f3)"

say "Окружение Python"
cd "$ROOT/backend"
if [ ! -x .venv/bin/python ]; then
    if ! "$PYTHON" -m venv .venv >/dev/null 2>&1; then
        rm -rf .venv
        [ "$PM" = apt ] && pkg_install "python3-venv" "$(basename "$PYTHON")-venv" 2>/dev/null || true
        "$PYTHON" -m venv .venv || fail "Не удалось создать окружение Python (на Debian/Ubuntu нужен пакет python3-venv)"
    fi
fi
.venv/bin/python -m pip install --quiet --upgrade pip </dev/null
.venv/bin/python -m pip install --quiet -r requirements.txt </dev/null
note "Готово"

exec .venv/bin/python -m app.wizard "$@"
