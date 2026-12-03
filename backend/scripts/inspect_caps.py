"""Что отдаёт CLI о возможностях: python scripts/inspect_caps.py"""
import asyncio
import json

import claude_agent_sdk as sdk


def short(v, n=900):
    s = json.dumps(v, ensure_ascii=False, default=lambda o: getattr(o, "__dict__", str(o)))
    return s[:n]


async def main():
    opts = sdk.ClaudeAgentOptions(cwd=r"D:\Projects\claude-web", setting_sources=["user", "project", "local"])
    async with sdk.ClaudeSDKClient(options=opts) as c:
        info = await c.get_server_info()
        cmds = info.get("commands") or []
        print("commands:", len(cmds), "| builtin:", sum(1 for x in cmds if x.get("builtin")))
        print("пример:", short(cmds[:3], 600))
        print("agents:", [a["name"] for a in info.get("agents") or []])
        mcp = await c.get_mcp_status()
        print("mcp type:", type(mcp).__name__)
        print("mcp:", short(mcp, 1500))
        ctx = await c.get_context_usage()
        print("context type:", type(ctx).__name__)
        print("context:", short(ctx, 1500))

asyncio.run(main())
