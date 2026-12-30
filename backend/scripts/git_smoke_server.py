"""Isolated git panel fixture: temporary repositories and fake agents; no production data.

    FRONTEND_DIST=<built dist> python scripts/git_smoke_server.py
Then open http://127.0.0.1:8794/test-login in the shared browser.
"""
import atexit
import os
import secrets
import subprocess
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, patch

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import RedirectResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
TEMP = tempfile.TemporaryDirectory(prefix='git-smoke-')
ROOT = Path(TEMP.name).resolve()
REPO = ROOT / 'Демо-проект'
REMOTE = ROOT / '.remote.git'


def git(cwd, *args):
    subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def write(name, text):
    path = REPO / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


git(ROOT, 'init', '-q', '--bare', '-b', 'main', str(REMOTE))
git(ROOT, 'init', '-q', '-b', 'main', str(REPO))
for key, value in (('user.name', 'Анна Иванова'), ('user.email', 'anna@example.com'), ('core.autocrlf', 'false')):
    git(REPO, 'config', key, value)
git(REPO, 'remote', 'add', 'origin', str(REMOTE))
write('README.md', '# Демо-проект\n\nПроверка панели git.\n')
write('src/app.ts', 'export function greet(name: string) {\n  return `Привет, ${name}`\n}\n')
git(REPO, 'add', '-A')
git(REPO, 'commit', '-qm', 'Первый коммит')
write('src/config.json', '{\n  "port": 8080\n}\n')
git(REPO, 'add', '-A')
git(REPO, 'commit', '-qm', 'Добавлен конфиг', '-m', 'Порт по умолчанию — 8080.')
git(REPO, 'push', '-q', '-u', 'origin', 'main')
git(REPO, 'switch', '-qc', 'release/1.0')
write('CHANGELOG.md', '## 1.0\n\n- Первый релиз\n')
git(REPO, 'add', '-A')
git(REPO, 'commit', '-qm', 'Готовим релиз 1.0')
git(REPO, 'push', '-q', 'origin', 'release/1.0')
git(REPO, 'switch', '-q', 'main')
git(REPO, 'branch', '-D', 'release/1.0')
git(REPO, 'switch', '-qc', 'feature/login')
write('src/login.ts', 'export const login = () => true\n')
git(REPO, 'add', '-A')
git(REPO, 'commit', '-qm', 'Черновик входа')
git(REPO, 'switch', '-q', 'main')
for name in ('develop', 'feature/auth/oauth', 'feature/auth/saml', 'fix/crash-on-start', 'fix/typo', 'release/2024/q4/hotfix'):
    git(REPO, 'branch', name)
git(REPO, 'push', '-q', 'origin', 'main:release/2.0', 'main:hotfix/urgent')
write('src/app.ts', 'export function greet(name: string) {\n  return `Здравствуйте, ${name}!`\n}\n\nexport const version = 2\n')
git(REPO, 'commit', '-qam', 'Новое приветствие')
write('README.md', '# Демо-проект\n\nПроверка панели git.\n\n## Запуск\n\nnpm start\n')
git(REPO, 'stash', 'push', '-q', '-m', 'черновик README')
write('src/config.json', '{\n  "port": 9090,\n  "debug": true\n}\n')
git(REPO, 'add', 'src/config.json')
write('src/app.ts', 'export function greet(name: string) {\n  return `Здравствуйте, ${name}!`\n}\n\nexport const version = 3\n')
write('docs/заметки.md', '# Заметки\n\nНовый файл.\n')
(ROOT / 'Без git').mkdir()
write('site/index.html', '<!doctype html><title>Демо-сайт</title><h1>Привет из локального сервера</h1>\n')

# Локальный сервер проекта для панели «Службы»; останавливается вместе с фикстурой.
SITE = subprocess.Popen([sys.executable, '-m', 'http.server', '8795', '--bind', '127.0.0.1'], cwd=REPO / 'site',
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
atexit.register(SITE.kill)

os.environ.update(DATA_DIR=TEMP.name, AUTH_USER='smoke', AUTH_PASSWORD_HASH='unused',
    SECRET_KEY=secrets.token_hex(32), ALLOWED_ORIGINS='http://127.0.0.1:8794', PORT='8794',
    PROJECT_ROOTS=TEMP.name, TELEGRAM_BOT_TOKEN='', TELEGRAM_ALLOWED_IDS='')
from test_conversations import FakeWorker

from app import main, auth
from app.bootstrap import initialize
from app import sessinfo
state = initialize(main.app)
sessinfo.list_sessions = lambda *args: []
sessinfo.get_session_info = lambda *args: None
state.mgr.codex_limits.get = AsyncMock(return_value=None)
patch('app.runner.Worker', FakeWorker).start()
patch('app.runner.CodexWorker', FakeWorker).start()


@asynccontextmanager
async def lifespan(app):
    yield
    await state.mgr.shutdown()
    SITE.kill()
    SITE.wait(10)
    TEMP.cleanup()


app = FastAPI(lifespan=lifespan)


@app.get('/test-login')
def login():
    response = RedirectResponse('/')
    response.set_cookie(auth.COOKIE_NAME, auth.make_token(state.cfg.secret_key, state.cfg.auth_user, 3600), httponly=True)
    return response


BROWSER_COMMANDS = []


@app.get('/test-fixture')
def fixture():
    return {'root': str(ROOT), 'repo': str(REPO), 'browser': BROWSER_COMMANDS}


@app.websocket('/api/browser/ws')
async def fake_browser(websocket: WebSocket):
    """Records what the panels ask the browser to do; never launches a real browser."""
    await websocket.accept()
    state = {'type': 'state', 'running': True, 'manual': False, 'control': False, 'url': 'about:blank',
             'tabs': [], 'dialog': None, 'width': 1280, 'height': 800, 'waiting': []}
    try:
        await websocket.receive_json()
        await websocket.send_json(state)
        while True:
            message = await websocket.receive_json()
            if message.get('op') == 'ping':
                continue
            BROWSER_COMMANDS.append(message)
            if message.get('op') == 'control':
                state['control'] = message.get('take') is True
            elif message.get('op') == 'action' and message['command'].get('action') == 'new_tab':
                state['url'] = message['command'].get('url', '')
                state['tabs'] = [{'id': '1', 'url': state['url'], 'active': True}]
            await websocket.send_json(state)
    except WebSocketDisconnect:
        pass


app.mount('/', main.app)

if __name__ == '__main__':
    uvicorn.run(app, host='127.0.0.1', port=8794)
