"""Что знает CLI о моделях и уровнях размышления: python scripts/inspect_models.py"""
import asyncio
import json
import typing

import claude_agent_sdk as sdk

print("EffortLevel:", typing.get_args(sdk.EffortLevel) or sdk.EffortLevel)
print("ThinkingConfig:", [c.__name__ for c in (sdk.ThinkingConfigAdaptive, sdk.ThinkingConfigEnabled, sdk.ThinkingConfigDisabled)])
for c in (sdk.ThinkingConfigAdaptive, sdk.ThinkingConfigEnabled, sdk.ThinkingConfigDisabled):
    print(" ", c.__name__, getattr(c, "__annotations__", {}))


async def main():
    opts = sdk.ClaudeAgentOptions(cwd=r"D:\Projects\claude-web", permission_mode="default")
    async with sdk.ClaudeSDKClient(options=opts) as client:
        info = await client.get_server_info()
        print(json.dumps({k: v for k, v in (info or {}).items() if k in ("models", "model", "commands") or "model" in k.lower() or "effort" in k.lower()},
                         ensure_ascii=False, indent=1)[:6000])
        print("keys:", list((info or {}).keys()))

asyncio.run(main())
