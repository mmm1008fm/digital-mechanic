"""Экраны как в приложении: у каждого раздела свой адрес, назад ведёт на машину, таблетка показывает раздел.

    uv run uvicorn app.main:app --port 8000
    ~/tg-read/venv/bin/python tests/browser/screens_e2e.py http://127.0.0.1:8000
"""

import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
errors: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("OK  " if cond else "FAIL") + " " + msg)
    if not cond:
        errors.append(msg)


def visible(page, selector: str) -> bool:
    return page.locator(selector).first.is_visible()


with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.on("pageerror", lambda e: errors.append(f"js: {e}"))
    page.goto(BASE + "/?full=1")
    page.wait_for_selector("#row-result:not(:empty)")
    check(visible(page, "#vehicle-value") and visible(page, "#hero img"), "телефон: главный экран с машиной и схемой")
    check(not visible(page, "#result-body") and not visible(page, ".pill"), "телефон: на главном нет разделов и таблетки")

    page.click(".row[data-row=result]")
    page.wait_for_selector("#result-body .status-anomaly")
    check(page.evaluate("location.hash") == "#/result", "строка Заключение открывает #/result")
    check(not visible(page, "#home") and visible(page, ".pill"), "в разделе нет главного экрана, есть таблетка")
    check(visible(page, "#scr-result .icon-btn.square"), "кнопка назад в тёмном квадрате")

    page.click("#scr-result .icon-btn.square")
    page.wait_for_selector("#home", state="visible")
    check(page.evaluate("location.hash") == "#/", "назад ведёт на машину")

    for row, screen, pill in (("nodes", "#scr-nodes", "nodes"), ("ask", "#scr-ask", "ask"), ("order", "#scr-order", None)):
        page.click(f".row[data-row={row}]")
        page.wait_for_selector(screen, state="visible")
        others = [s for s in ("#scr-result", "#scr-nodes", "#scr-ask", "#scr-order", "#scr-history") if s != screen]
        check(not any(visible(page, s) for s in others), f"{screen}: открыт только этот экран")
        if pill:
            check(page.locator(f".pill a.on[data-pill={pill}]").count() == 1, f"{screen}: точка под своей иконкой")
        page.go_back()
        page.wait_for_selector("#home", state="visible")
    check(True, "кнопка браузера «назад» возвращает на машину")

    page.goto(BASE + "/?full=1#/history")
    page.wait_for_selector("#hist-chart svg")
    check(visible(page, "#scr-history") and page.locator("#hist-list li").count() >= 2, "прямой адрес #/history: график и список")

    page.goto(BASE + "/?full=1&vehicle=demo-vehicle-01&session=demo-session-003")
    page.wait_for_selector("#result-body .status-retry")
    check(page.evaluate("location.hash") == "#/result", "ссылка из парка открывает заключение")

    wide = browser.new_page(viewport={"width": 1440, "height": 900})
    wide.goto(BASE + "/?full=1")
    wide.wait_for_selector("#result-body .status-anomaly")
    check(visible(wide, "#home") and visible(wide, "#scr-result"), "широкий: машина слева, заключение справа")
    wide.click(".row[data-row=nodes]")
    wide.wait_for_selector("#scr-nodes", state="visible")
    check(visible(wide, "#home") and not visible(wide, "#scr-result"), "широкий: справа только открытый раздел")
    browser.close()

print("ERRORS:", errors)
sys.exit(1 if errors else 0)
