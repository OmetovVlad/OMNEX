"""Verify the public app, auth boundary and both WebSockets without printing credentials."""
import asyncio
import hashlib
import hmac
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import websockets
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import auth


def check(url):
    url = url.rstrip('/')
    env = dotenv_values(ROOT / '.env')
    result = {'url': url}

    def request(path, body=None, token=None, origin=url):
        headers = {'Origin': origin, 'User-Agent': 'ClaudeCodex-deployment-check'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        if body is not None:
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(url + path, json.dumps(body).encode() if body is not None else None, headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    status, body = request('/api/health')
    assert status == 200 and json.loads(body).get('ok'), 'Public health check failed'
    result['https_health'] = True
    status, body = request('/')
    assert status == 200 and b'id="root"' in body, 'App HTML is missing'
    asset = re.search(rb'(?:src|href)="(/assets/[^"\s]+)"', body)
    assert asset, 'App assets are missing'
    assert request(asset.group(1).decode())[0] == 200, 'Asset download failed'
    result['frontend'] = True
    assert request('/api/sessions')[0] == 401, 'Sessions must require authentication'
    assert request('/api/browser/agent', {})[0] == 401, 'Agent bridge must require its own credential'
    assert request('/api/auth/logout', {}, origin='https://untrusted.invalid')[0] == 403, 'Cross-site request was accepted'
    result['auth_and_csrf'] = True

    if env.get('TELEGRAM_BOT_TOKEN') and env.get('TELEGRAM_ALLOWED_IDS'):
        uid = int(env['TELEGRAM_ALLOWED_IDS'].split(',')[0])
        fields = {'auth_date': str(int(time.time())), 'user': json.dumps({'id': uid}, separators=(',', ':'))}
        secret = hmac.new(b'WebAppData', env['TELEGRAM_BOT_TOKEN'].encode(), hashlib.sha256).digest()
        fields['hash'] = hmac.new(secret, '\n'.join(f'{k}={v}' for k,v in sorted(fields.items())).encode(), hashlib.sha256).hexdigest()
        status, body = request('/api/auth/telegram', {'init_data': urllib.parse.urlencode(fields)})
        assert status == 200, 'Telegram app login failed'
        token = json.loads(body)['token']
        result['telegram_login'] = True
    else:
        token = auth.make_token(env['SECRET_KEY'].encode(), env['AUTH_USER'], 120)
    status, body = request('/api/auth/me', token=token)
    assert status == 200 and json.loads(body)['authenticated'], 'Authenticated API request failed'
    assert request('/api/sessions', token=token)[0] == 200, 'Authenticated sessions request failed'
    result['authenticated_api'] = True

    async def sockets():
        ws_url = url.replace('https://', 'wss://', 1)
        async with websockets.connect(ws_url + '/api/ws', origin=url,
                additional_headers={'Cookie': auth.COOKIE_NAME + '=' + token}, open_timeout=15) as socket:
            assert json.loads(await asyncio.wait_for(socket.recv(), 15)), 'Chat initial state is missing'
        result['chat_websocket'] = True
        async with websockets.connect(ws_url + '/api/browser/ws', origin=url, open_timeout=15) as socket:
            await socket.send(json.dumps({'op':'auth', 'token':token}))
            message = json.loads(await asyncio.wait_for(socket.recv(), 25))
            assert message.get('type') in ('state', 'frame') and message.get('running'), 'Browser stream did not start'
        result['browser_websocket'] = True

    asyncio.run(sockets())
    return result


if __name__ == '__main__':
    print(json.dumps(check(sys.argv[1] if len(sys.argv)>1 else 'https://app.example.com'), ensure_ascii=False))
