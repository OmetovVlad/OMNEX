"""Switch this WebApp supervisor to its fixed domain after active turns finish."""
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import auth

STATE = ROOT / 'data' / 'server-claudecodex' / 'public-switch.json'


def log(message):
    with (ROOT / 'restart.log').open('a', encoding='utf-8-sig') as stream:
        stream.write(time.strftime('%Y-%m-%d %H:%M:%S ') + message + '\n')


def call(path, body=None):
    env = dotenv_values(ROOT / '.env')
    token = auth.make_token(env['SECRET_KEY'].encode(), env['AUTH_USER'], 120)
    req = urllib.request.Request('http://127.0.0.1:8787' + path,
        json.dumps(body).encode() if body is not None else None,
        {'Authorization':'Bearer '+token, 'Content-Type':'application/json'})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.load(response)


def main():
    log('Fixed-domain migration: waiting for active responses to finish')
    idle = None
    deadline = time.monotonic() + 3600
    while time.monotonic() < deadline:
        try:
            sessions = call('/api/sessions')
            busy = not isinstance(sessions, list) or any(s.get('running') or s.get('background') for s in sessions)
        except Exception:
            busy = True
        if busy:
            idle = None
        elif idle is None:
            idle = time.monotonic()
        elif time.monotonic()-idle >= 5:
            break
        time.sleep(2)
    else:
        raise RuntimeError('Backend remained busy; migration was not applied')
    if any(s.get('running') or s.get('background') for s in call('/api/sessions')):
        raise RuntimeError('New response started; migration was not applied')
    if not call('/api/browser/stop', {}).get('ok'):
        raise RuntimeError('Could not save the shared browser profile')
    script = r'''
$ErrorActionPreference = 'Stop'
$supervisorEndpoint = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 8786 | Where-Object { $_.OwningProcess -ne 0 } | Select-Object -First 1
$backendEndpoint = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 8787 -State Listen | Select-Object -First 1
$supervisor = Get-CimInstance Win32_Process -Filter "ProcessId=$($supervisorEndpoint.OwningProcess)"
$backend = Get-CimInstance Win32_Process -Filter "ProcessId=$($backendEndpoint.OwningProcess)"
if ($supervisor.CommandLine -notlike '*D:\Projects\claude-web\backend\scripts\supervisor.py*') { throw 'Unexpected supervisor port owner' }
if ($backend.CommandLine -notlike '*D:\Projects\claude-web\backend*' -or $backend.CommandLine -notlike '*-m app*') { throw 'Unexpected backend port owner' }
$legacy = @(Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" | Where-Object { $_.ParentProcessId -eq $supervisor.ProcessId -and $_.CommandLine -like '*claude-web\backend\cloudflared.log*' } | ForEach-Object { @{pid=$_.ProcessId; created=$_.CreationDate.ToUniversalTime().ToString('o')} })
Stop-Process -Id $supervisor.ProcessId -Force
Stop-Process -Id $backend.ProcessId -Force
ConvertTo-Json -Compress -InputObject $legacy
'''
    result = subprocess.run(['powershell','-NoProfile','-Command',script], capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise RuntimeError('Could not validate or stop the old WebApp processes')
    legacy = json.loads(result.stdout.strip() or '[]')
    child_env = {k:v for k,v in os.environ.items() if k not in dotenv_values(ROOT/'.env')}
    subprocess.Popen([str(ROOT/'.venv'/'Scripts'/'pythonw.exe'),str(ROOT/'scripts'/'supervisor.py')],
        cwd=ROOT, env=child_env, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(40):
        time.sleep(2)
        try:
            if call('/api/health').get('ok'):
                break
        except Exception:
            pass
    else:
        raise RuntimeError('New fixed-domain backend did not become healthy')
    url = dotenv_values(ROOT/'.env')['EXTERNAL_PUBLIC_URL']
    check = subprocess.run([sys.executable,str(ROOT/'scripts'/'check_domain.py'),url],
                           cwd=ROOT, capture_output=True, text=True, timeout=120)
    if check.returncode:
        raise RuntimeError('Fixed-domain public validation failed; rerun scripts/check_domain.py')
    verified = json.loads(check.stdout)
    STATE.write_text(json.dumps({'status':'verified','checks':verified,'legacy_tunnel_grace_seconds':600},indent=2),'utf-8')
    log('Fixed-domain migration verified: HTTPS, frontend, auth, Telegram login and both WebSockets passed')
    # Keep the old temporary link alive briefly so the user can open the new URL.
    time.sleep(600)
    for process in legacy:
        pid = int(process['pid'])
        created = process['created']
        cleanup = f'''
$p = Get-CimInstance Win32_Process -Filter "ProcessId={pid}" -ErrorAction SilentlyContinue
if ($p -and $p.Name -eq 'cloudflared.exe' -and $p.CommandLine -like '*claude-web\\backend\\cloudflared.log*' -and $p.CreationDate.ToUniversalTime().ToString('o') -eq '{created}') {{ Stop-Process -Id $p.ProcessId -Force }}
'''
        subprocess.run(['powershell','-NoProfile','-Command',cleanup],capture_output=True,timeout=15)
    log('Legacy temporary WebApp tunnel grace period ended; fixed-domain supervisor remains active')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        STATE.write_text(json.dumps({'status':'error','message':str(error)},indent=2),'utf-8')
        log('Fixed-domain migration requires attention: ' + str(error))
        raise
