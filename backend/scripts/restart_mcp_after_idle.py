"""Apply the MCP update after the current WebApp turn and verify live routes."""
import time

import api_client as api
from restart_after_idle import log, main as restart


def main():
    log("MCP update: waiting for active responses to finish")
    restart()
    for _ in range(6):
        try:
            token = api.token()
            installed = api.call("GET", "/api/codex/mcp", tok=token)
            catalog = api.call("GET", "/api/codex/mcp/catalog?q=context7", tok=token)
            if isinstance(installed, list) and isinstance(catalog, dict) and isinstance(catalog.get("servers"), list):
                log("MCP update verified: installed servers and live registry search return HTTP 200")
                return
        except Exception:
            pass
        time.sleep(3)
    log("MCP update verification failed: inspect backend.log")


if __name__ == "__main__":
    main()
