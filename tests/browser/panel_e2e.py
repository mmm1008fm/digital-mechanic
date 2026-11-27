"""Один экран с чатом и боковой панелью: двигатель с обведённым узлом и страница руководства.

    uv run uvicorn app.main:app --port 8000
    ~/tg-read/venv/bin/python tests/browser/panel_e2e.py http://127.0.0.1:8000
"""

import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
errors: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("OK  " if cond else "FAIL") + " " + msg)
    if not cond:
        errors.append(msg)


with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, height, tag in ((390, 844, "телефон"), (1440, 900, "широкий")):
        page = browser.new_page(viewport={"width": width, "height": height})
        page.on("pageerror", lambda e: errors.append(f"js: {e}"))
        page.goto(BASE + "/")
        page.wait_for_selector("#result-body .status-anomaly")
        check(page.locator("#result-body .status").is_visible() and page.locator("#question").is_visible(), f"{tag}: с первого экрана видны заключение и поле вопроса")
        check(page.locator("#drawer.is-open").count() == 0, f"{tag}: панель закрыта")

        page.click("#panel-open")
        page.wait_for_selector("#drawer.is-open")
        check(page.locator("#drawer-engine img").count() == 1, f"{tag}: в панели разрез двигателя")
        check(page.locator("#drawer-engine rect.frame").count() >= 1, f"{tag}: узел обведён рамкой")
        check("клапаны" in page.inner_text("#drawer-parts"), f"{tag}: подпись называет обведённые узлы")
        page.wait_for_function("document.activeElement && document.activeElement.id === 'panel-close'", timeout=3000)
        check(page.evaluate("document.activeElement.id") == "panel-close", f"{tag}: фокус на кнопке «Закрыть»")
        page.keyboard.press("Escape")
        page.wait_for_function("!document.querySelector('#drawer').classList.contains('is-open')")
        page.wait_for_function("document.activeElement && document.activeElement.id === 'panel-open'", timeout=3000)
        check(page.evaluate("document.activeElement.id") == "panel-open", f"{tag}: Escape закрывает, фокус возвращается")

        page.locator("#result-body .page-toggle").first.click()
        page.wait_for_selector("#drawer.is-open")
        page.locator("#drawer-page .page-mark").first.wait_for()
        check(page.locator("#drawer-manual").is_visible(), f"{tag}: клик по цитате открывает страницу руководства")
        check(page.locator("#result-body .page-mark").count() == 0, f"{tag}: в ленте подсветки нет, только в панели")
        page.click("#panel-close") if width < 1100 else page.mouse.click(40, 400)
        page.wait_for_function("!document.querySelector('#drawer').classList.contains('is-open')")
        check(True, f"{tag}: панель закрывается")
        page.close()
    browser.close()

print("ERRORS:", errors)
sys.exit(1 if errors else 0)
