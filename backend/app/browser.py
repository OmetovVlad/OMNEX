"""One persistent Edge profile with a separate hidden window for every chat or job.

Logins are shared by the profile. Each window (lane) has its own tabs, refs, dialog,
viewport, screencast and exclusive manual control, so chats work in parallel and wait
only for manual control of their own window or for a free window slot.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import stat
import os
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import async_playwright

from .browser_desktop import DesktopBrowser

WIDTH, HEIGHT = 1280, 800
DEFAULT_LANE = "main"
LANE_KEY = re.compile(r"[\w-]{1,128}", re.ASCII)
CAPABILITIES = {"upload_files": True, "save_image": True, "ownership_queue": True, "task_result": True, "windows": True}
log = logging.getLogger(__name__)

SNAPSHOT = """(prefix) => {
 const visible = e => !!(e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden');
 document.querySelectorAll('[data-webapp-ref]').forEach(e => e.removeAttribute('data-webapp-ref'));
 const files = [...document.querySelectorAll('input[type="file"]')];
 const nodes = [...new Set([...document.querySelectorAll('a,button,input,textarea,select,[role="button"],[role="link"],[contenteditable="true"]')].filter(visible).slice(0,250).concat(files))];
 const elements = nodes.map((e,i) => {
   const ref = prefix+'r'+i; e.setAttribute('data-webapp-ref',ref);
   const b = e.getBoundingClientRect();
   const dialog = e.closest('dialog,[role="dialog"],[aria-modal="true"]');
   return {ref,tag:e.tagName.toLowerCase(),type:e.type || undefined,
     bounds:{x:b.x,y:b.y,width:b.width,height:b.height},hidden:!visible(e),
     text:(e.getAttribute('aria-label') || e.labels?.[0]?.innerText || e.innerText || e.placeholder || e.name || '').slice(0,200),
     value:e.type === 'password' || e.type === 'file' ? undefined : e.value?.slice(0,200),href:e.href,
     ...(e.type === 'file' ? {accept:e.accept,multiple:e.multiple,disabled:e.disabled,
       directory:e.webkitdirectory, id:e.id, name:e.name,
       dialog:dialog ? {label:dialog.getAttribute('aria-label') || dialog.getAttribute('aria-labelledby') || dialog.id || '', active:visible(dialog)} : null,
       files:[...e.files].map(f=>({name:f.name,size:f.size}))} : {})};
 });
 // Pages often stack copies of one picture (blurred backdrop, preview): list each source once.
 const sources = new Set();
 const images = [...document.images].filter(e => e.complete && e.naturalWidth >= 256 && e.naturalHeight >= 256 && visible(e)
   && !sources.has(e.currentSrc) && sources.add(e.currentSrc)).slice(-20).map((e,i) => {
   const ref = e.getAttribute('data-webapp-ref') || prefix+'r'+(nodes.length+i); e.setAttribute('data-webapp-ref',ref);
   const b = e.getBoundingClientRect();
   return {ref,text:e.alt.slice(0,200),width:e.naturalWidth,height:e.naturalHeight,
     bounds:{x:b.x,y:b.y,width:b.width,height:b.height}};
 });
 return {title:document.title,url:location.href,text:document.body?.innerText.slice(0,18000),
   elements:elements.filter(e=>e.type !== 'file'),file_inputs:elements.filter(e=>e.type === 'file'),images};
}"""
IMAGE_INFO = """e => e.matches('img') && e.complete && e.naturalWidth
 ? {src:e.currentSrc || e.src, width:e.naturalWidth, height:e.naturalHeight} : null"""
IMAGE_DRAW = """(e, kind) => {
 const c = document.createElement('canvas'); c.width = e.naturalWidth; c.height = e.naturalHeight;
 const g = c.getContext('2d');
 if (kind === 'image/jpeg') { g.fillStyle = '#fff'; g.fillRect(0,0,c.width,c.height); }
 g.drawImage(e,0,0);
 return c.toDataURL(kind,0.93).split(',')[1];
}"""
IMAGE_TYPES = {".png": ("image/png", b"\x89PNG\r\n\x1a\n"), ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
               ".jpeg": ("image/jpeg", b"\xff\xd8\xff")}
MAX_IMAGE_BYTES = 50 * 1024**2


class BrowserError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _cancelled():
    return BrowserError("cancelled", "Ожидание браузера отменено: ход завершён или остановлен")


class Lane:
    """A chat's own window: tabs, refs, dialog, viewport, screencast and manual control."""

    def __init__(self, browser: Browser, key: str):
        self.browser, self.key = browser, key
        self.page = self.cdp = None
        self.tabs: dict[str, object] = {}
        self.lock = asyncio.Lock()  # one operation at a time in this window
        self.open_lock = asyncio.Lock()  # one window opening at a time
        self.stream_lock = asyncio.Lock()
        self.viewers: dict[str, asyncio.Queue] = {}
        self.owner = None  # viewer with manual control
        self.manual_expires_at = None
        self._manual_activity = None
        self._manual_timer = None
        self.manual_pending: set[str] = set()
        self.manual_generation = 0
        self.agent_sid = None
        self.waiters: list[dict] = []
        self.dialog = None
        self.dialog_opened = asyncio.Event()
        self.last_frame = None
        self._frame_task = None
        self.width, self.height = WIDTH, HEIGHT
        self.snapshot_prefix = None
        self.file_refs: dict[str, object] = {}
        self.used = time.monotonic()
        self.closed = False

    # --- state ---
    def url(self):
        return self.page.url if self.page and not self.page.is_closed() else ""

    def tab_id(self):
        return next((tid for tid, page in self.tabs.items() if page == self.page), None)

    def state(self):
        b = self.browser
        return {"running": bool(b.context), "mode": b.mode(), "local_login": b.manual_login(), "lane": self.key,
                "manual": self.owner is not None, "agent_sid": self.agent_sid,
                "manual_expires_at": self.manual_expires_at, "manual_idle_seconds": b.manual_idle_seconds,
                "capabilities": CAPABILITIES, "url": self.url(),
                "tabs": [{"id": tid, "url": p.url, "active": p == self.page}
                         for tid, p in self.tabs.items() if not p.is_closed()],
                "dialog": {"type": self.dialog.type, "message": self.dialog.message} if self.dialog else None,
                "width": self.width, "height": self.height,
                "waiting": b.waiting(self.key), "windows": b.windows()}

    def summary(self):
        return {"id": self.key, "url": self.url(), "agent": bool(self.agent_sid), "manual": self.owner is not None,
                "waiting": len(self.waiters), "viewers": len(self.viewers)}

    def broadcast(self):
        if not self.viewers:
            return
        state = self.state()
        for viewer, queue in self.viewers.items():
            Browser._put(queue, {"type": "state", **state, "control": self.owner == viewer})

    # --- pages ---
    def register(self, page):
        if page in self.tabs.values():
            return
        self.tabs[secrets.token_hex(6)] = page
        page.on("dialog", self._on_dialog)
        page.on("popup", lambda popup: self.browser._popup(self, popup))
        page.on("framenavigated", lambda _: self.broadcast())
        page.on("close", lambda _: self._page_closed(page))

    def _on_dialog(self, dialog):
        self.dialog = dialog
        self.dialog_opened.set()
        self.broadcast()

    def _page_closed(self, page):
        self.browser.forget(page)
        self.tabs = {tid: p for tid, p in self.tabs.items() if p is not page}
        if page is self.page and not self.closed:
            other = next((p for p in self.tabs.values() if not p.is_closed()), None)
            if other:
                self.browser.spawn(self.activate(other))
        self.broadcast()

    async def activate(self, page):
        self.snapshot_prefix = None
        async with self.stream_lock:
            if self._frame_task:
                self._frame_task.cancel()
            if self.cdp:
                try:
                    await self.cdp.detach()
                except Exception:
                    pass
            self.page, self.cdp, self.last_frame = page, None, None
            await page.set_viewport_size({"width": self.width, "height": self.height})
            await page.bring_to_front()  # selects the tab inside its hidden window
            self.browser.conceal()
            if self.viewers:
                self.cdp = await self.browser.context.new_cdp_session(page)
                cdp = self.cdp
                last_sent = 0.0

                async def frame(event):
                    nonlocal last_sent
                    try:
                        await cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
                        if cdp != self.cdp:
                            return
                        self.last_frame = event["data"]
                        if self._frame_task and not self._frame_task.done():
                            return

                        async def flush():
                            nonlocal last_sent
                            await asyncio.sleep(max(0, 0.08 - (time.monotonic() - last_sent)))
                            if cdp != self.cdp:
                                return
                            last_sent = time.monotonic()
                            state = self.state()
                            for viewer, queue in self.viewers.items():
                                Browser._put(queue, {"type": "frame", "data": self.last_frame, **state,
                                                     "control": self.owner == viewer})
                        self._frame_task = asyncio.create_task(flush())
                    except Exception:
                        pass  # tab/connection closed during a frame

                cdp.on("Page.screencastFrame", frame)
                await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 65,
                                                       "maxWidth": WIDTH, "maxHeight": HEIGHT, "everyNthFrame": 1})
                self.last_frame = base64.b64encode(await page.screenshot(type="jpeg", quality=65)).decode()
            self.browser.broadcast()

    async def ui(self, operation):
        """A native dialog suspends Playwright actions; keep manual dismissal available."""
        self.dialog_opened.clear()
        task = asyncio.ensure_future(operation)
        opened = asyncio.create_task(self.dialog_opened.wait())
        try:
            await asyncio.wait((task, opened), return_when=asyncio.FIRST_COMPLETED)
            if task.done():
                return await task
            # The outstanding click/navigation completes when the dialog is handled.
            task.add_done_callback(lambda done: done.exception() if not done.cancelled() else None)
        finally:
            opened.cancel()

    def reset(self):
        """Edge closed: pages and refs are gone; manual control and ownership end."""
        if self._frame_task:
            self._frame_task.cancel()
        self.page = self.cdp = self.last_frame = self.dialog = self.snapshot_prefix = None
        self.tabs.clear()
        self.file_refs.clear()
        self.clear_manual()
        self.agent_sid = None

    # --- manual control ---
    def clear_manual(self):
        if self._manual_timer:
            self._manual_timer.cancel()
            self._manual_timer = None
        self.owner = self.manual_expires_at = self._manual_activity = None
        self.browser.changed.set()

    def touch_manual(self, viewer):
        # Transport heartbeats and screencast frames are not user activity.
        if self.owner != viewer:
            return
        if self._manual_timer:
            self._manual_timer.cancel()
        activity = self._manual_activity = self.used = time.monotonic()
        self.manual_expires_at = time.time() + self.browser.manual_idle_seconds
        self._manual_timer = asyncio.get_running_loop().call_later(
            self.browser.manual_idle_seconds,
            lambda: self.browser.spawn(self.expire_manual(viewer, activity)))

    async def expire_manual(self, viewer, activity):
        async with self.lock:
            if self.owner != viewer or self._manual_activity != activity:
                return
            self.clear_manual()
            log.info("Manual browser control of %s released after user inactivity", self.key)
            self.browser.broadcast()
            self.browser.on_wait_change()

    # --- actions ---
    async def perform(self, op, data, sid):
        b = self.browser
        if self.dialog and op != "dialog":
            raise BrowserError("native_dialog", "На странице открыто диалоговое окно. Используйте действие dialog.")
        if op == "navigate":
            await self.ui(self.page.goto(b.url(data.get("url", "")), wait_until="domcontentloaded", timeout=25000))
        elif op in ("back", "forward", "reload"):
            fn = {"back": self.page.go_back, "forward": self.page.go_forward, "reload": self.page.reload}[op]
            await self.ui(fn(wait_until="domcontentloaded", timeout=25000))
        elif op == "new_tab":
            await self.activate(await b.open_tab(self))
            if data.get("url"):
                await self.ui(self.page.goto(b.url(data["url"]), wait_until="domcontentloaded", timeout=25000))
        elif op in ("select_tab", "close_tab"):
            target = self.tabs.get(str(data.get("tab")))
            if not target or target.is_closed():
                raise ValueError("Вкладка уже закрыта")
            if op == "select_tab":
                await self.activate(target)
            else:
                active = target == self.page
                await target.close()
                if active:
                    await self.activate(next((p for p in self.tabs.values() if not p.is_closed()), None)
                                        or await b.open_tab(self))
        elif op == "click":
            if data.get("ref"):
                await self.ui(self.element(data["ref"]).click())
            else:
                x, y = float(data["x"]), float(data["y"])
                if not (0 <= x <= self.width and 0 <= y <= self.height):
                    raise ValueError("Координаты вне страницы")
                await self.ui(self.page.mouse.click(x, y))
        elif op == "upload_files":
            return await self.upload_files(data)
        elif op == "save_image" and sid:
            return await self.save_image(data)
        elif op == "fill":
            await self.element(data.get("ref")).fill(str(data.get("text", ""))[:20000])
        elif op == "text":
            await self.page.keyboard.insert_text(str(data.get("text", ""))[:20000])
        elif op == "key":
            await self.ui(self.page.keyboard.press(str(data.get("key", ""))[:80]))
        elif op == "scroll":
            await self.page.mouse.wheel(max(-3000, min(3000, float(data.get("dx", 0)))),
                                        max(-3000, min(3000, float(data.get("dy", 500)))))
        elif op == "viewport":
            width = int(data.get("width", WIDTH))
            if width not in (430, WIDTH):
                raise ValueError("Доступна ширина 430 или 1280")
            self.width = width
            self.height = 600 if width == 430 else HEIGHT
            await self.activate(self.page)
        elif op == "dialog":
            if self.dialog:
                dialog, self.dialog = self.dialog, None
                if data.get("accept"):
                    await dialog.accept(str(data.get("text", "")))
                else:
                    await dialog.dismiss()
        elif op not in ("snapshot", "screenshot"):
            raise ValueError("Неизвестное действие браузера")
        b.broadcast()
        if op == "screenshot":
            return {"image": base64.b64encode(await self.page.screenshot(type="jpeg", quality=75)).decode()}
        if sid:
            if self.dialog:
                return self.state()
            return await self.snapshot(sid)
        return self.state()

    async def snapshot(self, sid):
        for handle in self.file_refs.values():
            try:
                await handle.dispose()
            except Exception:
                pass  # the page that owned the handle is gone
        self.snapshot_prefix = secrets.token_hex(8) + "-"
        result = await self.page.evaluate(SNAPSHOT, self.snapshot_prefix)
        self.file_refs = {}
        for field in result["file_inputs"]:
            element = await self.element(field["ref"]).element_handle(timeout=1000)
            if element:
                self.file_refs[field["ref"]] = element
        self.browser.observed_generation[sid] = (self, self.manual_generation)
        return {**result, "tab": self.tab_id(), "tabs": self.state()["tabs"]}

    def element(self, ref):
        ref = str(ref)
        if not self.snapshot_prefix or not re.fullmatch(re.escape(self.snapshot_prefix) + r"r\d+", ref):
            raise BrowserError("stale_ref", "Устаревший или неверный ref; вызовите свежий snapshot")
        return self.page.locator(f'[data-webapp-ref="{ref}"]')

    async def save_image(self, data):
        """Save one picture of the page to a new local file; the site session never leaves the browser."""
        locator = self.element(data.get("ref"))
        target = await asyncio.to_thread(self.browser._validate_target, data.get("path"))
        try:
            element = await locator.element_handle(timeout=2000)
            info = await element.evaluate(IMAGE_INFO)
        except Exception:
            raise BrowserError("stale_ref", "Картинка удалена или пересоздана; вызовите свежий snapshot") from None
        if not info:
            raise BrowserError("not_image", "Нужен ref загруженной картинки из snapshot.images")
        body = await self._image_bytes(element, info["src"], *IMAGE_TYPES[target.suffix.lower()])
        try:
            await asyncio.to_thread(self.browser._write_new, target, body)
        except FileExistsError:
            raise BrowserError("file_exists", "Файл уже существует; выберите другое имя") from None
        except OSError as exc:
            raise BrowserError("write_failed", f"Не удалось записать файл: {exc.strerror}") from None
        return {"status": "image_saved", "path": str(target), "size": len(body),
                "width": info["width"], "height": info["height"]}

    async def _image_bytes(self, element, src, kind, magic):
        # The original file keeps its quality and metadata; other formats and blob: go through a canvas.
        if urlparse(src).scheme in ("http", "https"):
            try:
                response = await self.page.context.request.get(src, timeout=30000)
                body = await response.body() if response.ok else b""
                await response.dispose()
            except Exception:
                body = b""
            if body.startswith(magic) and len(body) <= MAX_IMAGE_BYTES:
                return body
        try:
            body = base64.b64decode(await element.evaluate(IMAGE_DRAW, kind))
        except Exception:
            raise BrowserError("image_protected", "Сайт не даёт прочитать эту картинку") from None
        if not body.startswith(magic) or len(body) > MAX_IMAGE_BYTES:
            raise BrowserError("image_unreadable", "Картинку не удалось сохранить: она слишком большая или повреждена")
        return body

    async def upload_files(self, data):
        context = {"tab": self.tab_id(), "url": self.page.url, "ref": data.get("ref")}
        if not data.get("tab") or data["tab"] != self.tab_id():
            raise BrowserError("wrong_tab", "upload_files требует tab активной вкладки из свежего snapshot")
        self.element(data.get("ref"))  # validate generation before resolving the exact node
        # Hold the exact DOM node: a replacement must never silently get the files.
        element = self.file_refs.get(data.get("ref"))
        if not element:
            raise BrowserError("stale_ref", "Поле удалено или пересоздано; вызовите свежий snapshot")
        attrs = await element.evaluate("e => ({connected:e.isConnected, file:e.matches('input[type=file]'), multiple:e.multiple, accept:e.accept, disabled:e.disabled, directory:e.webkitdirectory})")
        if not attrs["connected"]:
            raise BrowserError("stale_ref", "Поле пересоздано; вызовите свежий snapshot")
        if not attrs["file"] or attrs["disabled"] or attrs["directory"]:
            raise BrowserError("invalid_file_input", "Нужно доступное input[type=file] без выбора каталога")
        files = await asyncio.to_thread(self.browser._validate_files, data.get("paths"))
        if len(files) > 1 and not attrs["multiple"]:
            raise BrowserError("multiple_false", "Это поле принимает только один файл (multiple=false)")
        accepts = [v.strip().lower() for v in attrs["accept"].split(",") if v.strip()]
        for path, meta in files:
            mime = {".mp4":"video/mp4", ".png":"image/png", ".jpg":"image/jpeg", ".jpeg":"image/jpeg"}[path.suffix.lower()]
            if accepts and not any(v == path.suffix.lower() or v == mime or (v.endswith("/*") and mime.startswith(v[:-1])) for v in accepts):
                raise BrowserError("accept_mismatch", f"Тип {path.suffix.lower()} не разрешён accept целевого поля")
        try:
            await element.set_input_files([str(p) for p, _ in files], timeout=15000)
        except Exception:
            # The input/change event might already have run. Never retry automatically.
            return {**context, "status": "outcome_unknown", "error": "Исход выбора файлов неизвестен; сначала проверьте snapshot/screenshot, не повторяйте автоматически", "files": [m for _, m in files]}
        self.snapshot_prefix = None
        return {**context, "status": "files_selected", "files": [m for _, m in files],
                "next": "snapshot: проверьте предпросмотр, порядок и ошибки площадки. Публикация не выполнялась"}


class Browser:
    def __init__(self, cfg):
        self.cfg = cfg
        self.secret = secrets.token_urlsafe(32)
        self.context = self.playwright = self.desktop = self.home = None
        self.lock = asyncio.Lock()  # Edge start and stop
        self.lanes: dict[str, Lane] = {}
        self.viewer_lanes: dict[str, Lane] = {}
        self.slot_waiters: list[dict] = []
        self.max_windows = max(1, int(os.getenv("WEBAPP_BROWSER_MAX_WINDOWS", "4")))
        self.window_idle_seconds = max(60.0, float(os.getenv("WEBAPP_BROWSER_WINDOW_IDLE_SECONDS", "1800")))
        self.manual_idle_seconds = max(30, float(os.getenv("WEBAPP_BROWSER_MANUAL_IDLE_SECONDS", "180")))
        self.agent_busy = lambda sid: False
        self.lane_of = lambda sid: sid  # agent session -> chat whose window it uses
        self.stopped = False
        self.changed = asyncio.Event()
        self.cancel_epoch = {}
        self.observed_generation = {}
        self.report_result = None
        self.on_wait_change = lambda: None
        self._tasks: set[asyncio.Future] = set()
        self._reaper = None

    def mcp_config(self, sid):
        return {"type": "stdio", "command": sys.executable,
                "timeout": 1900000,
                "args": [str(Path(__file__).with_name("browser_mcp.py"))],
                "env": {"WEBAPP_BROWSER_URL": f"http://127.0.0.1:{self.cfg.port}/api/browser/agent",
                        "WEBAPP_BROWSER_TOKEN": self.secret, "WEBAPP_BROWSER_SID": sid}}

    @staticmethod
    def mode():
        mode = (os.getenv("WEBAPP_BROWSER_MODE") or "").strip().lower() or ("desktop" if os.name == "nt" else "headless")
        if mode not in ("desktop", "headless"):
            raise ValueError("WEBAPP_BROWSER_MODE должен быть desktop или headless")
        return mode

    def manual_login(self):
        return (self.cfg.data_dir / "browser-profile" / ".manual-login").exists()

    # --- Edge lifecycle ---
    async def ensure(self):
        """Start Edge once; callers hold self.lock."""
        if self.manual_login():
            raise ValueError("Открыто обычное окно Edge для входа. Закройте его и возобновите трансляцию.")
        if self.context:
            return
        if self.desktop:
            await self.desktop.close()
            self.desktop = None
        if self.playwright:
            await self.playwright.stop()
        self.playwright = await async_playwright().start()
        channel = (os.getenv("WEBAPP_BROWSER_CHANNEL") or "").strip().lower() or ("msedge" if os.name == "nt" else "chromium")
        try:
            profile = (self.cfg.data_dir / "browser-profile").resolve()
            if self.mode() == "desktop":
                self.desktop = DesktopBrowser()
                self.context = await self.desktop.start(self.playwright, profile, channel, WIDTH, HEIGHT)
                # CDP attaches to the persistent default context. Keep the same
                # download policy as the headless context (no unattended files).
                session = await self.desktop.connection.new_browser_cdp_session()
                await session.send("Browser.setDownloadBehavior", {"behavior": "deny"})
                await session.detach()
            else:
                self.context = await self.playwright.chromium.launch_persistent_context(
                    str(profile), channel=channel, headless=True,
                    viewport={"width": WIDTH, "height": HEIGHT}, accept_downloads=False)
            cookies = self.cfg.data_dir / "browser-profile" / "webapp-cookies.json"
            if cookies.exists():
                await self.context.add_cookies(json.loads(cookies.read_text("utf-8")))
            self.context.set_default_timeout(10000)
            self.context.on("close", self._closed)
            # The hidden launch window keeps Edge running while chat windows open and close.
            self.home = self.context.pages[0] if self.context.pages else await self.context.new_page()
            if not self._reaper or self._reaper.done():
                self._reaper = asyncio.create_task(self._reap())
        except Exception:
            await self.close()
            raise

    def _closed(self):
        self.context = self.home = None
        for lane in list(self.lanes.values()):
            keep = lane.viewers or lane.waiters or lane.agent_sid
            lane.reset()
            if not keep:
                self._remove(lane)
        self.changed.set()
        self.broadcast()

    async def close(self):
        if self._reaper:
            self._reaper.cancel()
            self._reaper = None
        for lane in list(self.lanes.values()):
            keep = lane.viewers or lane.waiters
            lane.reset()
            if not keep:
                self._remove(lane)
        self.changed.set()
        context, desktop, playwright = self.context, self.desktop, self.playwright
        try:
            if context:
                try:
                    cookies = self.cfg.data_dir / "browser-profile" / "webapp-cookies.json"
                    cookies.write_text(json.dumps(await context.cookies()), "utf-8")
                except Exception:
                    log.warning("Could not persist browser cookies", exc_info=True)
        finally:
            try:
                if desktop:
                    await desktop.close()
                elif context:
                    await context.close()
            finally:
                try:
                    if playwright:
                        await playwright.stop()
                finally:
                    self.context = self.home = self.playwright = self.desktop = None
                    for task in list(self._tasks):
                        task.cancel()
                    self.broadcast()

    def spawn(self, coro):
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._spawned)
        return task

    def _spawned(self, task):
        self._tasks.discard(task)
        if not task.cancelled() and task.exception():
            log.debug("Browser background task failed", exc_info=task.exception())

    def conceal(self):
        if self.desktop:
            self.desktop.hide_all()

    def forget(self, page):
        if self.desktop:
            self.desktop.forget(page)

    # --- windows ---
    def lane_key(self, sid):
        try:
            key = self.lane_of(sid)
        except Exception:
            key = sid
        return key if isinstance(key, str) and LANE_KEY.fullmatch(key) else sid

    def windows(self):
        return {"open": len(self.lanes), "max": self.max_windows,
                "lanes": [lane.summary() for lane in self.lanes.values()]}

    def _idle(self, lane):
        return (not lane.viewers and lane.owner is None and not lane.manual_pending and not lane.waiters
                and not lane.lock.locked() and not lane.open_lock.locked()
                and not (lane.agent_sid and self.agent_busy(lane.agent_sid)))

    def _remove(self, lane):
        if self.lanes.get(lane.key) is lane:
            del self.lanes[lane.key]
        lane.closed = True

    def _drop(self, lane):
        """Close an idle chat window; the chat gets a fresh window next time."""
        pages = [page for page in lane.tabs.values() if not page.is_closed()]
        self._remove(lane)
        lane.reset()
        for page in pages:
            self.spawn(page.close())
        log.info("Closed idle browser window of %s", lane.key)

    def _reserve(self, key):
        """The chat's window slot, closing the least recently used idle window when all are open."""
        lane = self.lanes.get(key)
        if lane:
            return lane
        if len(self.lanes) >= self.max_windows:
            idle = [lane for lane in self.lanes.values() if self._idle(lane)]
            if not idle:
                return None
            self._drop(min(idle, key=lambda lane: lane.used))
        lane = self.lanes[key] = Lane(self, key)
        return lane

    def reap(self):
        now = time.monotonic()
        stale = [lane for lane in self.lanes.values()
                 if self._idle(lane) and now - lane.used >= self.window_idle_seconds]
        for lane in stale:
            self._drop(lane)
        if stale:
            self._notify()

    async def _reap(self):
        while True:
            await asyncio.sleep(min(30.0, max(.05, self.window_idle_seconds / 4)))
            self.reap()

    async def open_tab(self, lane):
        """A new tab of a chat; on the desktop it is a separate hidden window."""
        if self.desktop:
            page = await self.desktop.new_window(self.context, lane.width, lane.height)
            await page.goto("about:blank")
        else:
            page = await self.context.new_page()
        if lane.closed:
            self.spawn(page.close())
            raise BrowserError("cancelled", "Окно браузера закрыто; запрос не выполнялся, повторите действие")
        lane.register(page)
        return page

    async def _ensure_page(self, lane):
        async with self.lock:
            if self.stopped:  # the power button may have been pressed while this request waited
                raise BrowserError("browser_stopped", "Браузер остановлен пользователем. Откройте панель «Браузер», чтобы запустить его снова.")
            await self.ensure()
        async with lane.open_lock:
            if lane.page and not lane.page.is_closed():
                return
            page = next((p for p in lane.tabs.values() if not p.is_closed()), None) or await self.open_tab(lane)
            await lane.activate(page)

    def _popup(self, lane, page):
        if lane.closed:
            self.spawn(page.close())  # the opener's window was closed meanwhile
            return
        lane.register(page)
        self.spawn(self._show_popup(lane, page))

    async def _show_popup(self, lane, page):
        if self.desktop and self.context:
            await self.desktop.conceal(self.context, page)
        if not lane.closed and not page.is_closed():
            await lane.activate(page)

    # --- state ---
    @staticmethod
    def _put(queue, message):
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(message)

    def waiting(self, key=None):
        out = []
        for lane in self.lanes.values():
            if key is None or lane.key == key:
                reason = "manual" if lane.owner or lane.manual_pending else "browser_owned"
                out += [{"sid": w["sid"], "lane": lane.key, "position": i + 1, "since": w["since"], "reason": reason}
                        for i, w in enumerate(lane.waiters)]
        out += [{"sid": w["sid"], "lane": w["lane"], "position": i + 1, "since": w["since"], "reason": "windows_full"}
                for i, w in enumerate(self.slot_waiters) if key is None or w["lane"] == key]
        return out

    def state(self):
        return {"running": bool(self.context), "mode": self.mode(), "local_login": self.manual_login(),
                "capabilities": CAPABILITIES, "manual_idle_seconds": self.manual_idle_seconds,
                "manual": any(lane.owner for lane in self.lanes.values()),
                "windows": self.windows(), "waiting": self.waiting()}

    def status(self, sid):
        key = self.lane_key(sid)
        return (self.lanes.get(key) or Lane(self, key)).state()

    def context_for(self, sid, command):
        lane = self.lanes.get(self.lane_key(sid))
        return {"tab": lane.tab_id() if lane else None, "url": lane.url() if lane else "", "ref": command.get("ref")}

    def broadcast(self):
        for lane in list(self.lanes.values()):
            lane.broadcast()

    def _notify(self):
        self.broadcast()
        self.on_wait_change()

    # --- viewers ---
    async def subscribe(self, viewer, key=None):
        queue = asyncio.Queue(maxsize=3)
        if not (isinstance(key, str) and LANE_KEY.fullmatch(key)):
            key = max(self.lanes.values(), key=lambda lane: lane.used).key if self.lanes else DEFAULT_LANE
        self.stopped = False
        lane = self._reserve(key)
        if lane is None:
            raise BrowserError("windows_full", f"Открыто максимум окон браузера ({self.max_windows}), все заняты. "
                                               "Дождитесь окончания работы другого чата.")
        lane.viewers[viewer] = queue
        self.viewer_lanes[viewer] = lane
        lane.used = time.monotonic()
        if not self.manual_login():
            await self._ensure_page(lane)
            if not lane.cdp and lane.page:
                await lane.activate(lane.page)
            if lane.last_frame:
                self._put(queue, {"type": "frame", "data": lane.last_frame, **lane.state(), "control": False})
        self.broadcast()
        return queue

    async def unsubscribe(self, viewer):
        lane = self.viewer_lanes.pop(viewer, None)
        if lane is None:
            return
        lane.viewers.pop(viewer, None)
        lane.used = time.monotonic()
        if lane.owner == viewer:
            lane.clear_manual()
            self.on_wait_change()
        if not lane.viewers and lane.cdp:
            async with lane.stream_lock:
                if not lane.viewers and lane.cdp:
                    try:
                        await lane.cdp.detach()
                    except Exception:
                        pass
                    lane.cdp = None
        self.broadcast()

    def _viewer_lane(self, viewer):
        lane = self.viewer_lanes.get(viewer)
        if lane is None:
            raise ValueError("Панель браузера не подключена")
        return lane

    async def control(self, viewer, take):
        lane = self._viewer_lane(viewer)
        if take:
            lane.manual_pending.add(viewer)
            lane.manual_generation += 1
            self.changed.set()
        try:
            async with lane.lock:
                if take:
                    if lane.owner not in (None, viewer):
                        raise ValueError("Этим окном браузера уже управляют в другой вкладке WebApp")
                    lane.owner = viewer
                    lane.touch_manual(viewer)
                elif lane.owner == viewer:
                    lane.clear_manual()
                self.broadcast()
                self.on_wait_change()
        finally:
            lane.manual_pending.discard(viewer)
            self.changed.set()

    async def activity(self, viewer):
        lane = self.viewer_lanes.get(viewer)
        if lane:
            lane.touch_manual(viewer)
            lane.broadcast()

    @staticmethod
    def url(value):
        value = str(value).strip()
        if "://" not in value:
            value = "https://" + value
        if urlparse(value).scheme not in ("http", "https"):
            raise ValueError("Можно открывать только http:// и https://")
        return value

    # --- agents ---
    def finish(self, sid):
        """Called at turn end, stop and worker crash; also cancels pending requests."""
        self.cancel_epoch[sid] = self.cancel_epoch.get(sid, 0) + 1
        for lane in self.lanes.values():
            lane.waiters[:] = [w for w in lane.waiters if w["sid"] != sid]
            if lane.agent_sid == sid:
                lane.agent_sid = None
                lane.used = time.monotonic()
        self.slot_waiters[:] = [w for w in self.slot_waiters if w["sid"] != sid]
        self.changed.set()
        self._notify()

    async def _wait_changed(self, deadline, message):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise BrowserError("browser_wait_timeout", message)
        self.changed.clear()
        try:
            await asyncio.wait_for(self.changed.wait(), min(remaining, 0.25))
        except TimeoutError:
            pass

    async def _slot(self, sid, key, epoch, deadline):
        """The chat's window; a new window waits FIFO for a free slot."""
        lane = self.lanes.get(key)
        if lane:
            return lane
        waiter = {"sid": sid, "lane": key, "since": time.time()}
        self.slot_waiters.append(waiter)
        self._notify()
        try:
            while True:
                if self.cancel_epoch.get(sid, 0) != epoch:
                    raise _cancelled()
                lane = self.lanes.get(key)
                if lane is None and self.slot_waiters[0] is waiter:
                    lane = self._reserve(key)
                if lane:
                    return lane
                await self._wait_changed(deadline, f"Все окна браузера ({self.max_windows}) заняты другими чатами; "
                                                   "запрос не выполнялся. Используйте status или повторите ожидание")
        finally:
            if waiter in self.slot_waiters:
                self.slot_waiters.remove(waiter)
            self._notify()

    async def _acquire(self, sid, seconds):
        if not isinstance(seconds, (int, float)) or not 0 <= seconds <= 1800:
            raise BrowserError("invalid_wait", "wait_seconds должен быть от 0 до 1800")
        epoch = self.cancel_epoch.get(sid, 0)
        deadline = time.monotonic() + seconds
        lane = await self._slot(sid, self.lane_key(sid), epoch, deadline)
        # What the agent has seen of this window; a fresh window needs no "after manual control" snapshot.
        if (self.observed_generation.get(sid) or (None,))[0] is not lane:
            self.observed_generation[sid] = (lane, lane.manual_generation)
        waiter = {"sid": sid, "since": time.time()}
        lane.waiters.append(waiter)
        self._notify()
        try:
            while True:
                if self.cancel_epoch.get(sid, 0) != epoch:
                    raise _cancelled()
                async with lane.lock:
                    # Lifecycle callbacks release eagerly; this also recovers a lost worker.
                    if lane.agent_sid and lane.agent_sid != sid and not self.agent_busy(lane.agent_sid):
                        lane.agent_sid = None
                    first = lane.waiters and lane.waiters[0] is waiter
                    if not lane.owner and not lane.manual_pending and (lane.agent_sid == sid or (not lane.agent_sid and first)):
                        lane.agent_sid = sid
                        lane.used = time.monotonic()
                        return lane, epoch
                await self._wait_changed(deadline, "Истекло ожидание окна браузера; запрос не выполнялся. "
                                                   "Используйте status или повторите ожидание")
        finally:
            if waiter in lane.waiters:
                lane.waiters.remove(waiter)
            self._notify()

    async def action(self, data, *, viewer=None, sid=None):
        op = data.get("action")
        if sid and op == "status":
            return self.status(sid)
        if sid and op == "release":
            self.finish(sid)
            return {"status": "released", **self.status(sid)}
        if sid and op == "report_result":
            if not self.report_result:
                raise BrowserError("not_a_job", "Структурированный результат доступен заданиям WebApp")
            return self.report_result(sid, data)
        if sid:
            lane, epoch = await self._acquire(sid, data.get("wait_seconds", 300))
        else:
            lane, epoch = self._viewer_lane(viewer), None
        async with lane.lock:
            if viewer and lane.owner != viewer:
                raise ValueError("Сначала нажмите «Взять управление»")
            if viewer:
                lane.touch_manual(viewer)
            if sid and self.cancel_epoch.get(sid, 0) != epoch:
                raise BrowserError("cancelled", "Действие отменено: ход завершён или остановлен")
            if sid and (lane.owner or lane.manual_pending):
                raise BrowserError("manual_control", "Пользователь взял управление; после возврата вызовите snapshot")
            if sid and op != "snapshot" and self.observed_generation.get(sid) != (lane, lane.manual_generation):
                raise BrowserError("snapshot_required", "После ручного управления нужен свежий snapshot; действие не выполнялось")
            if self.stopped:
                raise BrowserError("browser_stopped", "Браузер остановлен пользователем. Откройте панель «Браузер», чтобы запустить его снова.")
            if lane.closed:
                raise BrowserError("cancelled", "Окно браузера закрыто; запрос не выполнялся, повторите действие")
            lane.used = time.monotonic()
            await self._ensure_page(lane)
            lane.agent_sid = sid or lane.agent_sid
            return await lane.perform(op, data, sid)

    def _validate_target(self, raw):
        """A new PNG/JPEG path inside the allowed roots; its folder must already exist."""
        if not isinstance(raw, str) or not Path(raw).is_absolute():
            raise BrowserError("invalid_paths", "path: абсолютный путь нового файла")
        path = Path(raw)
        if path.suffix.lower() not in IMAGE_TYPES:
            raise BrowserError("unsupported_type", "Картинка сохраняется в PNG, JPG или JPEG")
        # Check both the supplied path and its final target using the same allowlist.
        if not self.cfg.path_allowed(str(path)):
            raise BrowserError("forbidden_file", "Путь файла не разрешён PROJECT_ROOTS")
        try:
            path = path.parent.resolve(strict=True) / path.name
        except OSError:
            raise BrowserError("missing_folder", "Папка для файла не найдена") from None
        if not self.cfg.path_allowed(str(path)):
            raise BrowserError("forbidden_file", "Итоговый путь файла не разрешён PROJECT_ROOTS")
        if path.exists() or path.is_symlink():
            raise BrowserError("file_exists", "Файл уже существует; выберите другое имя")
        return path

    @staticmethod
    def _write_new(path, body):
        with path.open("xb") as stream:
            stream.write(body)

    def _validate_files(self, paths):
        if not isinstance(paths, list) or not paths or any(not isinstance(p, str) for p in paths):
            raise BrowserError("invalid_paths", "paths: непустой список абсолютных путей")
        validated = []
        limit = int(os.getenv("WEBAPP_BROWSER_MAX_FILE_BYTES", str(2 * 1024**3)))
        for raw in paths:
            path = Path(raw)
            if not path.is_absolute():
                raise BrowserError("invalid_paths", "Нужен абсолютный локальный путь")
            # Check both the supplied path and its final target using the same allowlist.
            if not self.cfg.path_allowed(str(path)):
                raise BrowserError("forbidden_file", "Путь файла не разрешён PROJECT_ROOTS")
            try:
                path = path.resolve(strict=True)
                if not self.cfg.path_allowed(str(path)):
                    raise BrowserError("forbidden_file", "Итоговый путь файла не разрешён PROJECT_ROOTS")
                if not path.is_file():
                    raise BrowserError("not_file", "Путь должен указывать на обычный файл")
                with path.open("rb") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode):
                        raise BrowserError("not_file", "Путь должен указывать на обычный файл")
                    stream.read(1)  # verify readability without exposing contents
            except FileNotFoundError:
                raise BrowserError("missing_file", "Файл не найден") from None
            except IsADirectoryError:
                raise BrowserError("not_file", "Путь указывает на каталог") from None
            except PermissionError:
                raise BrowserError("unreadable_file", "Нет доступа для чтения файла") from None
            if path.suffix.lower() not in (".mp4", ".png", ".jpg", ".jpeg"):
                raise BrowserError("unsupported_type", "Поддерживаются MP4, PNG, JPG и JPEG")
            if info.st_size > limit:
                raise BrowserError("file_too_large", f"Размер файла превышает {limit} байт")
            validated.append((path, {"name": path.name, "size": info.st_size}))
        return validated
