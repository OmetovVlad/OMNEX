from __future__ import annotations

from fastapi import APIRouter

from app.api.dependencies import BrowserDep

router = APIRouter()


@router.get("/browser")
async def browser_state(browser: BrowserDep):
    return browser.state()


@router.post("/browser/stop")
async def browser_stop(browser: BrowserDep):
    async with browser.lock:
        browser.stopped = True
        await browser.close()
    return {"ok": True}
