"""Offline regressions for Claude limit resets (/limit-reset): python scripts/test_limit_resets.py"""
import asyncio
import io
import json
import sys
import tempfile
import time
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.accounts import Account
from app.limit_resets import (LimitResets, RateLimited, ResetError, claim_limit_reset, oauth_token, organization,
                              parse_limit_resets, read_limit_resets)
from app.runner import Manager

ORG = "11111111-2222-3333-4444-555555555555"

GRANT = {
    "id": "full-reset-2612", "label": "One full limit reset (December 2026)", "resets_total": 1, "resets_left": 1,
    "starts_at": "2026-12-21T19:00:00+00:00", "ends_at": "2999-12-25T07:59:00+00:00",
    "clears": ["five_hour", "seven_day"], "paused": False, "usable_now": True, "use_requires_limit": False,
    "type": "full", "unavailable_reason": None, "gives_back_weekly": False,
}


def usage(**block):
    return {"five_hour": {"utilization": 9.0}, "cedar_ember": {
        "eligible": True, "ineligible_reason": None, "at_limit": False, "exhausted": [], "grants": [GRANT],
        "next_grant_id": GRANT["id"], "cooldown_until": None, **block}}


class ParseTests(unittest.TestCase):
    def test_grant_is_normalized(self):
        result = parse_limit_resets(usage())
        self.assertEqual(result["available"], 1)
        grant = result["grants"][0]
        self.assertEqual((grant["id"], grant["type"], grant["left"], grant["total"]), ("full-reset-2612", "full", 1, 1))
        self.assertEqual(grant["startsAt"], 1797879600.0)
        self.assertTrue(grant["usableNow"])
        self.assertFalse(grant["requiresLimit"])

    def test_ineligible_or_missing_block_has_no_resets(self):
        self.assertIsNone(parse_limit_resets(usage(eligible=False, ineligible_reason="surface", grants=[])))
        self.assertIsNone(parse_limit_resets({"five_hour": {}}))
        self.assertIsNone(parse_limit_resets({"cedar_ember": None}))

    def test_used_and_expired_grants_are_skipped(self):
        used = {**GRANT, "id": "used", "resets_left": 0}
        expired = {**GRANT, "id": "expired", "ends_at": "2000-01-01T00:00:00Z"}
        self.assertIsNone(parse_limit_resets(usage(grants=[used, expired, "junk"])))

    def test_several_grants_are_summed_and_sorted_by_deadline(self):
        later = {**GRANT, "id": "five", "type": "session", "resets_left": 2, "resets_total": 4,
                 "ends_at": None, "usable_now": False, "use_requires_limit": True}
        result = parse_limit_resets(usage(grants=[later, GRANT]))
        self.assertEqual(result["available"], 3)
        self.assertEqual([g["id"] for g in result["grants"]], ["full-reset-2612", "five"])
        self.assertTrue(result["grants"][1]["requiresLimit"])

    def test_paused_grants_are_hidden_and_kind_follows_cli_rules(self):
        self.assertIsNone(parse_limit_resets(usage(grants=[{**GRANT, "paused": True}])))
        for expected, extra in (
            ("fable", {"type": "weekly", "gives_back_weekly": True}),
            ("session", {"type": None, "clears": ["five_hour"]}),
            ("weekly", {"type": None, "clears": ["seven_day"]}),
            ("full", {"type": "new-kind", "clears": ["five_hour", "seven_day"]}),
        ):
            self.assertEqual(parse_limit_resets(usage(grants=[{**GRANT, **extra}]))["grants"][0]["type"], expected)


class TokenTests(unittest.TestCase):
    def account(self, credentials, kind="managed"):
        home = Path(self.tmp.name)
        (home / ".credentials.json").write_text(json.dumps(credentials), "utf-8")
        return Account("c_test", "claude", "Test", kind, dir=str(home))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_managed_account_token_and_expiry(self):
        fresh = {"claudeAiOauth": {"accessToken": "fresh", "expiresAt": (time.time() + 3600) * 1000}}
        self.assertEqual(oauth_token(self.account(fresh)), "fresh")
        stale = {"claudeAiOauth": {"accessToken": "stale", "expiresAt": (time.time() - 1) * 1000}}
        self.assertIsNone(oauth_token(self.account(stale)))
        self.assertIsNone(oauth_token(self.account({"mcpOAuth": {}})))

    def test_token_account_and_other_engines(self):
        self.assertEqual(oauth_token(Account("c_t", "claude", "T", "token", token="oat")), "oat")
        self.assertIsNone(oauth_token(Account("x_t", "codex", "X", "managed", dir=self.tmp.name)))


class RequestTests(unittest.TestCase):
    account = Account("c_t", "claude", "T", "token", token="secret")

    def test_request_identifies_as_running_cli(self):
        response = io.BytesIO(json.dumps(usage()).encode())
        with patch("app.limit_resets.urllib.request.urlopen", return_value=response) as urlopen:
            result = read_limit_resets(self.account, "2.1.353")
        request = urlopen.call_args.args[0]
        self.assertIn("cedar_ember=1", request.full_url)
        self.assertEqual(request.get_header("User-agent"), "claude-cli/2.1.353 (external, cli)")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")
        self.assertEqual(result["available"], 1)

    def http_error(self, code, retry_after=None):
        headers = Message()
        if retry_after is not None:
            headers["Retry-After"] = retry_after
        return urllib.error.HTTPError("https://api.anthropic.com", code, "error", headers, io.BytesIO(b"{}"))

    def test_rate_limit_and_auth_errors(self):
        with patch("app.limit_resets.urllib.request.urlopen", side_effect=self.http_error(429, "600")):
            with self.assertRaises(RateLimited) as caught:
                read_limit_resets(self.account, "2.1.353")
        self.assertEqual(caught.exception.retry_after, 600)
        with patch("app.limit_resets.urllib.request.urlopen", side_effect=self.http_error(429)):
            with self.assertRaises(RateLimited) as caught:
                read_limit_resets(self.account, "2.1.353")
        self.assertEqual(caught.exception.retry_after, 120)
        with patch("app.limit_resets.urllib.request.urlopen", side_effect=self.http_error(401)):
            self.assertIsNone(read_limit_resets(self.account, "2.1.353"))


class CacheTests(unittest.IsolatedAsyncioTestCase):
    account = Account("c_t", "claude", "T", "token", token="secret")

    async def test_concurrent_reads_share_one_request(self):
        cache = LimitResets(lambda: "2.1.353")
        with patch("app.limit_resets.read_limit_resets", return_value={"available": 1}) as read:
            results = await asyncio.gather(*(cache.get(self.account) for _ in range(3)))
        self.assertEqual(read.call_count, 1)
        self.assertTrue(all(r == {"available": 1} for r in results))

    async def test_rate_limit_keeps_previous_answer_until_retry(self):
        cache = LimitResets(lambda: "2.1.353")
        with patch("app.limit_resets.read_limit_resets", return_value={"available": 2}):
            await cache.get(self.account)
        cache.values[self.account.id] = (0, {"available": 2})  # срок кэша вышел
        with patch("app.limit_resets.read_limit_resets", side_effect=RateLimited(300)) as read:
            self.assertEqual(await cache.get(self.account), {"available": 2})
            self.assertEqual(await cache.get(self.account), {"available": 2})
        self.assertEqual(read.call_count, 1)

    async def test_missing_cli_version_skips_request(self):
        def broken():
            raise OSError("no cli")
        cache = LimitResets(broken)
        with patch("app.limit_resets.read_limit_resets") as read, self.assertLogs("app.limit_resets", level="WARNING"):
            self.assertIsNone(await cache.get(self.account))
        read.assert_not_called()


class ClaimRequestTests(unittest.TestCase):
    def claim(self, **urlopen):
        with patch("app.limit_resets.urllib.request.urlopen", **urlopen) as call:
            return claim_limit_reset("secret", ORG, "2.1.353", "full-reset-2612", "req-1"), call

    def test_request_matches_cli_protocol(self):
        answer = {"result": "reset", "resets_left": 0, "cleared": ["five_hour"], "weekly_resets_at": "2026-12-29T02:00:00Z"}
        result, call = self.claim(return_value=io.BytesIO(json.dumps(answer).encode()))
        request = call.call_args.args[0]
        self.assertEqual(request.full_url, f"https://api.anthropic.com/api/organizations/{ORG}/reset_rate_limits")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(json.loads(request.data),
                         {"program": "cedar_ember", "grant_id": "full-reset-2612", "request_id": "req-1"})
        self.assertEqual((result["result"], result["left"], result["cleared"]), ("reset", 0, ["five_hour"]))

    def test_unclear_answers_are_not_success(self):
        def http(code):
            return urllib.error.HTTPError("https://api.anthropic.com", code, "error", Message(), io.BytesIO(b"{}"))
        for error, expected in ((http(429), "rate_limited"), (http(401), "auth_error"), (http(500), "error"),
                                (TimeoutError(), "error"), (urllib.error.URLError("down"), "error")):
            self.assertEqual(self.claim(side_effect=error)[0]["result"], expected)
        for body in (b"<html>", b"[]", b"{}"):
            self.assertEqual(self.claim(return_value=io.BytesIO(body))[0]["result"], "error")
        self.assertEqual(self.claim(return_value=io.BytesIO(b'{"result": "surprise"}'))[0]["result"], "unavailable")


class UseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name)
        (home / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
            "accessToken": "secret", "expiresAt": (time.time() + 3600) * 1000, "organizationUuid": ORG}}), "utf-8")
        self.account = Account("c_m", "claude", "M", "managed", dir=str(home))
        self.cache = LimitResets(lambda: "2.1.353")
        self.grants = [GRANT]
        patcher = patch("app.limit_resets.read_limit_resets",
                        side_effect=lambda *_: parse_limit_resets(usage(grants=self.grants)))
        self.read = patcher.start()
        self.addCleanup(patcher.stop)

    async def use(self, *answers, grant="full-reset-2612"):
        with patch("app.limit_resets.claim_limit_reset", side_effect=answers) as claim:
            try:
                return await self.cache.use(self.account, grant), claim
            except ResetError as exc:
                return str(exc), claim

    @staticmethod
    def answer(result, left=None, cleared=()):
        return {"result": result, "left": left, "cleared": list(cleared), "weeklyResetsAt": None}

    async def test_success_consumes_the_grant(self):
        self.assertEqual(organization(self.account), ORG)
        done, claim = await self.use(self.answer("reset", 0, ["five_hour", "seven_day"]))
        self.assertEqual(done["message"], "Лимиты сброшены")
        self.assertEqual(done["cleared"], ["five_hour", "seven_day"])
        self.assertEqual(claim.call_args.args[:4], ("secret", ORG, "2.1.353", "full-reset-2612"))
        self.assertIsNone(await self.cache.get(self.account))
        text, claim = await self.use(self.answer("reset"))
        claim.assert_not_called()  # сброса больше нет — запрос не уходит
        self.assertIn("Ничего не потрачено", text)

    async def test_lost_answer_is_retried_with_the_same_request_id(self):
        self.grants = [{**GRANT, "resets_left": 2, "resets_total": 2}]
        text, first = await self.use({"result": "error"})
        self.assertIn("второй сброс не спишется", text)
        _, second = await self.use({"result": "rate_limited"})
        done, third = await self.use(self.answer("reset", 1))
        ids = {c.call_args.args[4] for c in (first, second, third)}
        self.assertEqual(len(ids), 1)
        self.assertEqual((await self.cache.get(self.account))["available"], 1)
        _, fourth = await self.use(self.answer("reset", 0))  # исход известен — это уже новый сброс
        self.assertNotIn(fourth.call_args.args[4], ids)

    async def test_refusal_does_not_reuse_request_id(self):
        text, first = await self.use(self.answer("cooldown"))
        self.assertIn("Этот не потрачен", text)
        _, second = await self.use(self.answer("not_limited"))
        self.assertNotEqual(first.call_args.args[4], second.call_args.args[4])

    async def test_unusable_or_unknown_grant_never_reaches_server(self):
        self.grants = [{**GRANT, "usable_now": False}]
        for grant in ("full-reset-2612", "missing", "../evil"):
            text, claim = await self.use(self.answer("reset"), grant=grant)
            claim.assert_not_called()
            self.assertIn("Ничего не потрачено", text)

    async def test_parallel_clicks_spend_one_reset(self):
        with patch("app.limit_resets.claim_limit_reset", return_value=self.answer("reset", 0)) as claim:
            results = await asyncio.gather(*(self.cache.use(self.account, "full-reset-2612") for _ in range(3)),
                                           return_exceptions=True)
        self.assertEqual(claim.call_count, 1)
        self.assertEqual(sum(isinstance(r, ResetError) for r in results), 2)


class ClearedLimitsTests(unittest.TestCase):
    def test_cleared_windows_drop_to_zero_and_week_keeps_its_day(self):
        manager, sent = Manager.__new__(Manager), []
        with tempfile.TemporaryDirectory() as tmp:
            manager.limits_path = Path(tmp) / "limits.json"
            manager.publish_all = sent.append
            manager.limit_waits = SimpleNamespace(limits_changed=lambda account: None)
            manager.limits_by = {"c": {"status": "rejected", "overage": None, "updated": 1, "windows": {
                "five_hour": {"utilization": 1, "resetsAt": 100}, "seven_day": {"utilization": .5, "resetsAt": 200},
                "seven_day_opus": {"utilization": .3, "resetsAt": 200}}}}
            manager.limits_cleared("c", ["five_hour", "seven_day", "seven_day_cowork"], None)
            windows = json.loads(manager.limits_path.read_text("utf-8"))["c"]["windows"]
        self.assertEqual((windows["five_hour"]["utilization"], windows["five_hour"]["resetsAt"]), (0, None))
        self.assertEqual((windows["seven_day"]["utilization"], windows["seven_day"]["resetsAt"]), (0, 200))
        self.assertEqual(windows["seven_day_opus"]["utilization"], .3)
        self.assertNotIn("seven_day_cowork", windows)
        self.assertEqual(sent[0]["type"], "limits")


if __name__ == "__main__":
    unittest.main()
