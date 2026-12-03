"""Apply the git panel API after active replies finish and record its actual availability."""
import json
import time
from pathlib import Path
from urllib.parse import urlencode

import api_client as api
import restart_after_idle

ROOT = Path(__file__).resolve().parents[1]
STATUS = ROOT / (api.E.get('DATA_DIR') or 'data') / 'git-update.json'


def record(status, detail=None):
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(json.dumps({'status': status, 'at': time.time(), 'detail': detail}, ensure_ascii=False), encoding='utf-8')


def main():
    record('waiting_for_idle')
    try:
        restart_after_idle.main()
        token = api.token()
        status = api.call('GET', '/api/git/status?' + urlencode({'path': str(ROOT.parent)}), tok=token)
        repos = api.call('POST', '/api/git/repos', {'paths': []}, tok=token)
        # claude-web itself is not a repository: the new API answers with its own 404 text,
        # while the old backend has no such route at all (POST /api/git/repos is not a list there).
        live = status.get('HTTP') is None or status.get('detail') == 'Папка не находится в git-репозитории'
        if not live or not isinstance(repos, list):
            raise RuntimeError(f'API git недоступен: {status}')
        record('applied', {'repos': len(repos)})
    except Exception as exc:
        record('error', str(exc))
        raise


if __name__ == '__main__':
    main()
