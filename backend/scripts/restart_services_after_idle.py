"""Apply the project services API after active replies finish and record its actual availability."""
import json
import time
from pathlib import Path

import api_client as api
import restart_after_idle

ROOT = Path(__file__).resolve().parents[1]
STATUS = ROOT / (api.E.get('DATA_DIR') or 'data') / 'services-update.json'


def record(status, detail=None):
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(json.dumps({'status': status, 'at': time.time(), 'detail': detail}, ensure_ascii=False), encoding='utf-8')


def main():
    record('waiting_for_idle')
    try:
        restart_after_idle.main()
        result = api.call('GET', '/api/services', tok=api.token())
        # The WebApp itself listens on its port, so the new API must list it as a protected system process.
        system = [p for p in result.get('processes', []) if p.get('system')] if isinstance(result, dict) else []
        if not system:
            raise RuntimeError(f'API служб недоступен: {result}')
        record('applied', {'system': [p.get('role') for p in system], 'docker': result.get('docker')})
    except Exception as exc:
        record('error', str(exc))
        raise


if __name__ == '__main__':
    main()
