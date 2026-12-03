"""Apply the explorer API after active replies finish and record its actual availability."""
import json
import time
from pathlib import Path
from urllib.parse import urlencode

import api_client as api
import restart_after_idle

ROOT = Path(__file__).resolve().parents[1]
STATUS = ROOT / (api.E.get('DATA_DIR') or 'data') / 'explorer-update.json'


def record(status, detail=None):
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(json.dumps({'status': status, 'at': time.time(), 'detail': detail}, ensure_ascii=False), encoding='utf-8')


def main():
    record('waiting_for_idle')
    try:
        restart_after_idle.main()
        token = api.token()
        path = str(ROOT / 'FILES.md')
        resolved = api.call('GET', '/api/fs/resolve?' + urlencode({'path': path}), tok=token)
        preview = api.call('GET', '/api/fs/preview?' + urlencode({'path': path}), tok=token)
        if not resolved.get('path') or preview.get('kind') != 'text':
            raise RuntimeError('Новые API проводника пока недоступны')
        record('applied')
    except Exception as exc:
        record('error', str(exc))
        raise


if __name__ == '__main__':
    main()
