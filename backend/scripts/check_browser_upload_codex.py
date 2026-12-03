"""Opt-in real Codex CLI check: generated local media, isolated profile, no schedules.

Run from backend: .venv/Scripts/python.exe -m scripts.check_browser_upload_codex
Uses the configured Codex model and account. Never visits social networks.
"""
import asyncio
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

from app.codex import CodexWorker
from scripts.test_browser_uploads import UploadMCPTests


async def main():
    fixture = UploadMCPTests()
    await fixture.asyncSetUp()
    proc = None
    try:
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            raise RuntimeError('ffmpeg is required for a playable local MP4 fixture')
        encode = await asyncio.create_subprocess_exec(ffmpeg, '-v', 'error', '-y', '-f', 'lavfi',
            '-i', 'color=c=blue:s=64x64:d=0.4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(fixture.video),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        _, errors = await encode.communicate()
        if encode.returncode:
            raise RuntimeError(errors.decode(errors='replace'))
        worker = CodexWorker.__new__(CodexWorker)
        worker.sid = 'upload-fixture'
        worker.cwd = str(fixture.root)
        worker.data = {}
        worker.mgr = SimpleNamespace(browser=fixture.browser, prefs=SimpleNamespace(
            get=lambda sid: {'mode': 'acceptEdits', 'model': 'default', 'effort': None}))
        args = worker._args([])  # exactly the MCP injection used for scheduled CLI runs
        prompt = f'''Perform this local WebApp MCP integration test using ONLY webapp_browser.browser.
Do not use shell, JavaScript, other tools, external websites, accounts or publishing.
1. Navigate to {fixture.url} and inspect snapshot.file_inputs, including hidden fields in the dialog.
2. upload_files to the Video media input using snapshot tab/ref and paths {json.dumps([str(fixture.video)], ensure_ascii=False)}.
3. Take a fresh snapshot and screenshot; verify video preview filename.
4. Navigate to the SAME fixture URL to reset the form; upload_files to Carousel media with these paths in EXACT order:
{json.dumps([str(fixture.first), str(fixture.second)], ensure_ascii=False)}.
5. Take a fresh snapshot, verify card names/order, fill Caption with "Codex MCP verified" using its fresh ref, take screenshot.
6. release browser. Final response must state whether each transfer and preview succeeded. Never claim publication.
If a tool is missing, stop and report it. Do not attempt a workaround.'''
        proc = await asyncio.create_subprocess_exec(*args, cwd=fixture.root,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env={**os.environ, 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'})
        stdout, stderr = await asyncio.wait_for(proc.communicate(prompt.encode()), 300)
        events = []
        for line in stdout.decode('utf-8', 'replace').splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        calls = [e['item'] for e in events if e.get('type') == 'item.completed' and e.get('item', {}).get('type') == 'mcp_tool_call']
        actions = [c.get('arguments', {}).get('action') for c in calls if c.get('server') == 'webapp_browser']
        uploads = [c for c in calls if c.get('arguments', {}).get('action') == 'upload_files']
        if len(uploads) != 2 or proc.returncode:
            for event in events:
                item = event.get('item', {})
                if event.get('type') == 'item.completed' and item.get('type') == 'agent_message':
                    print('CLI response:', item.get('text', '')[:4000])
            for call in calls:
                print('MCP call:', call.get('arguments'), 'error:', call.get('error'))
                for content in (call.get('result') or {}).get('content', []):
                    if content.get('type') == 'text':
                        print('MCP text:', content.get('text', '')[:4000])
        # Verify browser state too: assertions cannot rely on the model's final claim.
        assert proc.returncode == 0, f'Codex process exited {proc.returncode}'
        assert len(uploads) == 2, actions
        assert all(not c.get('error') for c in uploads), 'MCP upload failed'
        upload_results = []
        for call in uploads:
            result = call.get('result') or {}
            assert not result.get('isError'), 'MCP rejected upload'
            data = json.loads(next(c['text'] for c in result['content'] if c['type'] == 'text'))
            assert data['status'] == 'files_selected', data.get('status')
            upload_results.append(data)
        assert actions.count('screenshot') >= 2, actions
        window = fixture.browser.lanes['upload-fixture']  # the session's own browser window
        text = await window.page.locator('#preview').inner_text()
        assert text.index(fixture.first.name) < text.index(fixture.second.name), text
        assert await window.page.locator('#caption').input_value() == 'Codex MCP verified'
        assert window.agent_sid is None, 'CLI did not release ownership'
        summary = {'status': 'passed', 'cli_exit': proc.returncode, 'mcp_actions': actions,
            'uploads': [{'paths': c['arguments']['paths'], 'ref': c['arguments'].get('ref'),
                         'tab': c['arguments'].get('tab'), 'result': r} for c, r in zip(uploads, upload_results)],
            'preview_order_verified': True, 'caption_verified': True, 'released': True,
            'publications': 0, 'profile': 'isolated temporary profile'}
        target = Path(__file__).resolve().parents[1] / 'data' / 'browser-upload-codex-check.json'
        target.write_text(json.dumps(summary, ensure_ascii=False, indent=2), 'utf-8')
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    finally:
        if proc and proc.returncode is None:
            proc.kill()
            await proc.wait()
        await fixture.asyncTearDown()


if __name__ == '__main__':
    asyncio.run(main())
