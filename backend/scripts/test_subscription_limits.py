"""Offline regressions for account-scoped Codex subscription usage."""
import asyncio
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.codex import SubscriptionLimits, _read_subscription_limits


class ProtocolTests(unittest.TestCase):
    def read_limits(self, account, usage):
        class Process:
            stdin = io.BytesIO()
            stdout = io.BytesIO(b"\n".join(json.dumps(frame).encode() for frame in [
                {"id": 1, "result": {}},
                {"method": "account/updated", "params": {}},
                {"id": 2, "result": {"account": account}},
                {"id": 3, "result": usage},
            ]))
            def poll(self): return 0
            def wait(self, **kwargs): return 0

        with patch("app.codex._codex_cmd", return_value=["codex"]), patch("app.codex.subprocess.Popen", return_value=Process()):
            return _read_subscription_limits()

    def test_codex_bucket_percentages_and_account(self):
        result = self.read_limits({"type": "chatgpt", "email": "codex@example.com"}, {
            "rateLimits": {"primary": {"usedPercent": 99}},
            "rateLimitsByLimitId": {"codex": {
                "primary": {"usedPercent": 25, "windowDurationMins": 300, "resetsAt": 12345},
                "secondary": {"usedPercent": 0, "windowDurationMins": 10080, "resetsAt": None},
            }},
        })
        self.assertEqual(result["account"], "codex@example.com")
        self.assertEqual(result["windows"]["primary"], {"utilization": .25, "resetsAt": 12345, "name": "5 ч"})
        self.assertEqual(result["windows"]["secondary"]["utilization"], 0)
        self.assertEqual(result["windows"]["secondary"]["name"], "Неделя")

    def test_api_key_and_missing_usage_have_no_subscription_limits(self):
        self.assertIsNone(self.read_limits({"type": "apiKey"}, {}))
        self.assertIsNone(self.read_limits({"type": "chatgpt"}, {}))

    def test_legacy_snapshot_and_actual_window_duration(self):
        result = self.read_limits({"type": "chatgpt"}, {"rateLimits": {
            "primary": {"usedPercent": 100, "windowDurationMins": 60},
        }})
        self.assertEqual(result["windows"]["primary"]["name"], "1 ч")
        self.assertEqual(result["windows"]["primary"]["utilization"], 1)


class CacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_reads_share_fetch_and_turn_invalidates(self):
        cache = SubscriptionLimits()
        with patch("app.codex._read_subscription_limits", return_value={"account": "first"}) as read:
            results = await asyncio.gather(cache.get(), cache.get(), cache.get())
            self.assertEqual(read.call_count, 1)
            self.assertTrue(all(r["account"] == "first" for r in results))
            cache.invalidate()
            read.return_value = {"account": "second"}
            self.assertEqual((await cache.get())["account"], "second")
            self.assertEqual(read.call_count, 2)

    async def test_failed_refresh_clears_previous_account(self):
        cache = SubscriptionLimits()
        with patch("app.codex._read_subscription_limits", return_value={"account": "first"}) as read:
            await cache.get()
            cache.invalidate()
            read.side_effect = TimeoutError()
            with self.assertLogs("app.codex", level="WARNING"):
                self.assertIsNone(await cache.get())
            self.assertIsNone(await cache.get())
            self.assertEqual(read.call_count, 2)


if __name__ == "__main__":
    unittest.main()
