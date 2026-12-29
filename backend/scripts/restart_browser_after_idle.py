"""Apply browser changes after all active turns finish; verify live capabilities."""
import json
import subprocess
import sys
from pathlib import Path

import api_client as api
from restart_after_idle import log, main as restart


def main():
    log('Browser desktop update: waiting for active responses to finish')
    restart()
    try:
        state = api.call('GET', '/api/browser', tok=api.token())
        if state.get('mode') != 'desktop':
            raise RuntimeError('backend has not enabled the desktop browser runtime')
        expected = {'upload_files': True, 'save_image': True, 'ownership_queue': True, 'task_result': True, 'windows': True}
        if state.get('capabilities') != expected:
            raise RuntimeError('backend does not advertise new browser capabilities')
        message = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}
        bridge = Path(__file__).resolve().parents[1] / 'app' / 'browser_mcp.py'
        result = subprocess.run([sys.executable, str(bridge)], input=json.dumps(message)+'\n',
                                capture_output=True, text=True, timeout=10)
        tool = json.loads(result.stdout)['result']['tools'][0]
        actions = tool['inputSchema']['properties']['action']['enum']
        if not all(action in actions for action in ('upload_files', 'save_image', 'status', 'release', 'report_result')):
            raise RuntimeError('bridge schema is incomplete')
        log('Browser desktop update verified: live backend mode, capabilities and stdio MCP schema passed')
    except Exception as exc:
        log(f'Browser update was not verified: {type(exc).__name__}; inspect backend/restart.log and retry after idle')


if __name__ == '__main__':
    main()
