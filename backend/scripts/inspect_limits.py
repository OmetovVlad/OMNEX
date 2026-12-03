"""Какие события о лимитах присылает CLI: python scripts/inspect_limits.py"""
import asyncio
import json

import claude_agent_sdk as sdk


async def main():
    opts = sdk.ClaudeAgentOptions(cwd=r"D:\Projects\claude-web", model="haiku", max_turns=1)
    async with sdk.ClaudeSDKClient(options=opts) as c:
        await c.query("Ответь одним словом: ок")
        async for m in c.receive_response():
            if isinstance(m, sdk.RateLimitEvent):
                i = m.rate_limit_info
                print("RATE:", i.rate_limit_type, i.status, "util=", i.utilization, "resets=", i.resets_at)
                print("  raw:", json.dumps(i.raw, ensure_ascii=False)[:600])
            elif isinstance(m, sdk.ResultMessage):
                print("result ok")

asyncio.run(main())
