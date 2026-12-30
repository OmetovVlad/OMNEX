"""Isolated explorer UI fixture with fake agents; no production sessions or tasks."""
import base64
import os
import secrets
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
TEMP = tempfile.TemporaryDirectory(prefix='explorer-smoke-')
ROOT = Path(TEMP.name)
(ROOT / 'Проект').mkdir()
(ROOT / 'Проект' / 'Вложенная папка').mkdir()
(ROOT / 'Проект' / 'README.md').write_text('''# Тест проводника

**Оформленный документ** с таблицей, списком и подсветкой кода.

## Возможности

- Просмотр Markdown
- Изменение ширины панелей

| Панель | Размер |
| --- | --- |
| Предпросмотр | Настраивается |
| Проводник | Настраивается |

```typescript
export const message = "Привет, мир"
```

[Открыть пример](example.ts) · [К возможностям](#возможности)

![Локальное изображение](image.png)
''', encoding='utf-8')
(ROOT / 'Проект' / 'example.ts').write_text('export const message = "Привет, мир"\n', encoding='utf-8')
(ROOT / 'Проект' / '.hidden.txt').write_text('hidden', encoding='utf-8')
(ROOT / 'Проект' / 'binary.bin').write_bytes(b'MZ\x00\x02')
(ROOT / 'Проект' / 'image.png').write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='))
(ROOT / 'Другая папка').mkdir()
os.environ.update(DATA_DIR=TEMP.name, AUTH_USER='smoke', AUTH_PASSWORD_HASH='unused',
    SECRET_KEY=secrets.token_hex(32), ALLOWED_ORIGINS='http://127.0.0.1:8793', PORT='8793',
    PROJECT_ROOTS=TEMP.name, TELEGRAM_BOT_TOKEN='', TELEGRAM_ALLOWED_IDS='')
from test_conversations import FakeWorker

# Accounts are migrated inside the temporary DATA_DIR; no CLI login is needed.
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
    TEMP.cleanup()


app = FastAPI(lifespan=lifespan)


@app.get('/test-login')
def login():
    response = RedirectResponse('/#/files')
    response.set_cookie(auth.COOKIE_NAME, auth.make_token(state.cfg.secret_key, state.cfg.auth_user, 3600), httponly=True)
    return response


@app.get('/test-fixture')
def fixture():
    return {'root': str(ROOT), 'project': str(ROOT / 'Проект'), 'agent_calls': len(FakeWorker.calls)}


@app.websocket('/api/browser/ws')
async def fake_browser(websocket: WebSocket):
    """The layout test must never launch or control another browser."""
    await websocket.accept()
    try:
        await websocket.receive_json()
        await websocket.send_json({'type': 'state', 'running': False, 'manual': False, 'control': False,
            'url': 'about:blank', 'tabs': [], 'dialog': None, 'width': 1280, 'height': 800, 'waiting': []})
        while True:
            message = await websocket.receive_json()
            if message.get('op') == 'ping':
                await websocket.send_json({'type': 'pong'})
    except WebSocketDisconnect:
        pass


app.mount('/', main.app)

if __name__ == '__main__':
    uvicorn.run(app, host='127.0.0.1', port=8793)
