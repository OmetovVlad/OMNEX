"""Скриншоты для README на демо-данных (scripts/demo_server.py): без реальных чатов, аккаунтов и путей.

    python scripts/readme_shots.py [http://127.0.0.1:8796] [../docs/images]
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8796"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else Path(__file__).resolve().parents[2] / "docs" / "images")
OUT.mkdir(parents=True, exist_ok=True)


def open_page(browser, width, height, scale):
    context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=scale,
                                  locale="ru-RU", color_scheme="dark")
    context.add_init_script("localStorage.setItem('theme', 'dark')")
    page = context.new_page()
    page.on("pageerror", lambda e: print("PAGE ERROR", e))
    page.goto(BASE + "/demo-login")
    page.get_by_text("Промокоды в корзине").first.wait_for()
    page.wait_for_timeout(800)
    return page


def shot(page, name):
    page.wait_for_timeout(600)
    page.screenshot(path=str(OUT / f"{name}.png"))
    print("saved", name)


def scroll_to(page, text, block="start"):
    page.locator(f"text={text}").first.evaluate(f"el => el.scrollIntoView({{block: '{block}'}})")


def banners(browser):
    """Баннер README (1280×427) и превью для соцсетей (1280×640) из docs/banner.html, в 2×."""
    html = (OUT.parent / "banner.html").resolve().as_uri()
    for name, height, query in (("banner", 427, ""), ("social-preview", 640, "?social")):
        context = browser.new_context(viewport={"width": 1280, "height": height}, device_scale_factor=2)
        page = context.new_page()
        page.goto(html + query)
        page.evaluate("document.fonts.ready")
        page.wait_for_timeout(500)
        # JPEG: градиенты фона так в разы легче, а превью GitHub ограничено 1 МБ.
        page.screenshot(path=str(OUT / f"{name}.jpg"), type="jpeg", quality=90)
        print("saved", name)
        context.close()


with sync_playwright() as p:
    browser = p.chromium.launch(channel="msedge")
    banners(browser)
    if "--banner-only" in sys.argv:
        browser.close()
        sys.exit()

    # 1. Чат с развёрнутыми действиями агента; 2. рядом панель git с открытым diff.
    page = open_page(browser, 1440, 900, 2)
    page.get_by_role("button", name="Действия · 6").click()
    scroll_to(page, "Write(src/lib/promo.ts)")
    shot(page, "screen-chat")
    page.get_by_role("button", name="Git", exact=True).last.click()
    page.get_by_role("button", name="cart.ts").first.click()
    shot(page, "screen-git")
    page.context.close()

    # 3. Офис агентов в демо-режиме.
    page = open_page(browser, 1440, 900, 2)
    page.get_by_role("button", name="Офис агентов").first.click()
    page.get_by_role("button", name="Демо", exact=True).click()
    page.wait_for_timeout(2500)
    shot(page, "screen-office")
    page.context.close()

    # 4. Телефон (как в Telegram Mini App): конец ответа — таблица и пример кода; затем diff правки.
    page = open_page(browser, 390, 844, 3)
    scroll_to(page, "Что сделано")
    shot(page, "phone-chat")
    page.get_by_role("button", name="Действия · 6").click()
    scroll_to(page, "Edit(src/lib/cart.ts)")
    shot(page, "phone-diff")
    page.context.close()
    browser.close()
