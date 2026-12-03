"""Трекер «Офиса агентов»: события ленты → комната, действие, субагенты, лимит за ход."""

import unittest
from types import SimpleNamespace

from app.activity import Activity, quota_delta, zone_of


class FakeManager:
    def __init__(self):
        self.limits_by = {"acc": {"windows": {"five_hour": {"utilization": 0.10, "resetsAt": 1000}}}}
        self.conversations = SimpleNamespace(owners={})
        self.workers = {}
        self.sent = []

    def engine_of(self, sid):
        return "codex" if sid.startswith("cx") else "claude"

    def account_for(self, sid, engine):
        return SimpleNamespace(id="acc")

    def _publish_all(self, msg):
        self.sent.append(msg)


def event(op, **fields):
    return {"type": "event", "ev": {"op": op, **fields}}


class ActivityTest(unittest.TestCase):
    def setUp(self):
        self.mgr = FakeManager()
        self.activity = Activity(self.mgr)

    def agent(self, sid="s1"):
        return self.activity.agents[sid]

    def test_zones(self):
        self.assertEqual(zone_of("Bash")[0], "terminal")
        self.assertEqual(zone_of("Edit")[0], "desk")
        self.assertEqual(zone_of("Grep")[0], "library")
        self.assertEqual(zone_of("mcp__webapp_browser__browser")[0], "web")
        self.assertEqual(zone_of("mcp__claude_ai_Linear__save_issue"), ("workshop", "MCP · Linear"))
        self.assertEqual(zone_of("Task")[0], "meeting")
        self.assertEqual(zone_of("AskUserQuestion")[0], "reception")

    def test_turn_walks_between_rooms(self):
        a = self.activity
        a.observe("s1", event("state", running=True, model="opus"))
        self.assertEqual((self.agent().zone, self.agent().phase), ("desk", "thinking"))
        a.observe("s1", event("add", item={"kind": "tool", "id": "t1", "name": "Bash", "input": {}, "result": None, "streaming": True}))
        a.observe("s1", event("patch", id="t1", set={"input": {"command": "npm test\nmore"}}))
        self.assertEqual((self.agent().zone, self.agent().detail), ("terminal", "npm test"))
        a.observe("s1", event("add", item={"kind": "permission", "id": "perm:x", "tool": "Bash"}))
        self.assertEqual((self.agent().zone, self.agent().phase), ("reception", "waiting"))
        a.observe("s1", event("patch", id="perm:x", set={"state": "allowed"}))
        self.assertEqual(self.agent().zone, "terminal")
        a.observe("s1", event("patch", id="t1", set={"result": {"text": "ok", "is_error": False}}))
        self.assertEqual((self.agent().zone, self.agent().phase), ("desk", "thinking"))
        a.observe("s1", event("delta", id="x", text="..."))  # куски текста игнорируются
        a.observe("s1", event("add", item={"kind": "result", "id": "r", "duration_ms": 5000, "usage": {"output_tokens": 10}, "is_error": False}))
        a.observe("s1", event("state", running=False))
        agent = self.agent()
        self.assertEqual((agent.zone, agent.phase, agent.turn_tools, agent.model), ("lounge", "done", 1, "opus"))
        kinds = [e["kind"] for e in a.feed]
        self.assertEqual(kinds[0], "start")
        self.assertIn("waiting", kinds)
        self.assertEqual(kinds[-1], "done")

    def test_error_turn(self):
        a = self.activity
        a.observe("s1", event("state", running=True))
        a.observe("s1", event("add", item={"kind": "error", "id": "e", "text": "boom"}))
        a.observe("s1", event("state", running=False))
        self.assertEqual(self.agent().phase, "error")

    def test_subagents_from_registry(self):
        import tempfile
        from pathlib import Path
        from app.agents import Registry
        self.mgr.activity = self.activity
        self.mgr._publish = lambda sid, msg: None
        self.mgr.agents = Registry(self.mgr, Path(tempfile.mkdtemp()))
        a = self.activity
        a.observe("s1", event("state", running=True))
        self.mgr.agents.upsert("s1", "task1", name="Explore", description="Найти тесты", zone="library",
                               action="Изучает код", detail="def test")
        a.agents_changed("s1")
        sub = a._subs(self.agent())[0]
        self.assertEqual((sub["type"], sub["zone"], sub["detail"]), ("Explore", "library", "def test"))
        self.assertTrue(any("Explore" in e["text"] for e in a.feed))
        self.mgr.agents.upsert("s1", "task1", status="completed")
        a.agents_changed("s1")
        self.assertTrue(any("закончил" in e["text"] for e in a.feed))

    def test_conversation_child_maps_to_chat(self):
        self.mgr.conversations.owners["cx-child"] = SimpleNamespace(sid="chat1")
        self.activity.observe("cx-child", event("state", running=True))
        self.assertIn("chat1", self.activity.agents)
        self.assertEqual(self.activity.agents["chat1"].engine, "codex")

    def test_quota_delta_tolerates_reset_jitter(self):
        before = {"primary": {"utilization": 0.03, "resetsAt": 1796206032}}
        after = {"primary": {"utilization": 0.05, "resetsAt": 1796206027, "name": "5 ч"}}
        self.assertEqual(quota_delta(before, after)[0]["delta"], 2.0)
        moved = {"primary": {"utilization": 0.01, "resetsAt": 1796206032 + 5 * 3600}}
        self.assertIsNone(quota_delta(before, moved)[0]["delta"])

    def test_quota_per_turn(self):
        a = self.activity
        a.observe("s1", event("state", running=True))
        a.quota_sample("s1", {"five_hour": {"utilization": 0.135, "resetsAt": 1000}})
        a.observe("s1", event("state", running=False))
        self.assertEqual(self.agent().quota[0]["delta"], 3.5)

    def test_snapshot_lists_live_workers(self):
        self.mgr.workers["w1"] = SimpleNamespace(started_turn=0)
        snap = self.activity.snapshot()
        self.assertEqual([a["sid"] for a in snap["agents"]], ["w1"])
        self.assertEqual(snap["agents"][0]["zone"], "lounge")


if __name__ == "__main__":
    unittest.main()
