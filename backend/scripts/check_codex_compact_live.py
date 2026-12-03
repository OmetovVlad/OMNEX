"""Opt-in smoke test: a disposable conversation, compact, then exec resume."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.codex import _codex_cmd
from app.codex_compact import compact_thread


def run(cwd, prompt, thread=None):
    args = _codex_cmd() + ["exec", "--json", "--skip-git-repo-check", "-C", cwd,
                           "--sandbox", "read-only", "-m", "gpt-6.1-sol",
                           "-c", 'model_reasoning_effort="low"']
    args += ["resume", thread, "-"] if thread else ["-"]
    result = subprocess.run(args, input=prompt, capture_output=True, text=True, encoding="utf-8", timeout=180)
    if result.returncode:
        raise RuntimeError(result.stderr[-1500:])
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    thread = next(e["thread_id"] for e in events if e["type"] == "thread.started")
    answer = " ".join(e["item"].get("text", "") for e in events if e["type"] == "item.completed" and e.get("item", {}).get("type") == "agent_message")
    return thread, answer


with tempfile.TemporaryDirectory(prefix="codex-compact-check-") as cwd:
    thread, _ = run(cwd, "Remember the marker violet-7429. Reply only OK. Do not use tools.")
    compact_thread(_codex_cmd(), thread, cwd, {"model": "gpt-6.1-sol", "effort": "low", "mode": "plan"}, lambda proc: None)
    print("Native compaction completed", flush=True)
    resumed, answer = run(cwd, "What marker did I ask you to remember? Reply only with the marker. Do not use tools.", thread)
    assert resumed == thread and "violet-7429" in answer, "Continuation did not preserve the marker"
    print("Same thread resumed via exec; remembered marker", flush=True)
