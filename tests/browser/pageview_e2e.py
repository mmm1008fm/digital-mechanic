"""Страница руководства рядом с ответом: таблица сеткой, подсвеченная строка, сворачивание.

    uv run --with playwright python tests/browser/pageview_e2e.py http://127.0.0.1:8000 /tmp/shots
"""

import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = sys.argv[2] if len(sys.argv) > 2 else "."
errors: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("OK  " if cond else "FAIL") + " " + msg)
    if not cond:
        errors.append(msg)


with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, tag in [(1280, "wide"), (375, "narrow")]:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda e: errors.append(f"js: {e}"))
        page.goto(BASE + "/?view=all")
        page.wait_for_selector("#session:not([disabled])")
        page.select_option("#session", "demo-session-002")
        page.wait_for_selector(".status-anomaly")
        page.fill("#question", "Какой зазор впускного клапана?")
        page.click("#ask-form button[type=submit]")
        page.wait_for_selector("#answers .answer")
        # Страница руководства открывается в боковой панели, цитата подсвечена только там.
        citation = page.locator("#answers .answer .citation").first
        toggle = citation.locator(".page-toggle")
        check(toggle.inner_text().startswith("Страница 5"), f"{tag} ссылка на страницу руководства у цитаты")
        toggle.click()
        page.locator("#drawer-page table").first.wait_for()
        view = page.locator("#drawer-page")
        check(page.locator("#drawer.is-open").count() == 1, f"{tag} панель открылась")
        check(view.locator("th").first.inner_text() == "Параметр", f"{tag} таблица показана сеткой с заголовками")
        marked = view.locator("tr.page-mark")
        check(marked.count() == 1 and "0,25–0,30" in marked.inner_text() and "Впускной" in marked.inner_text(), f"{tag} подсвечена строка ответа")
        check("Выпускной клапан" in view.inner_text() and "Таблица 4" in view.inner_text(), f"{tag} видны соседние строки и остальная страница")
        check("Место ответа подсвечено" in view.inner_text(), f"{tag} пояснение о подсветке")
        check(page.locator("#drawer-pdf").get_attribute("href").endswith("#page=5"), f"{tag} ссылка на оригинал PDF в панели")
        check(page.locator("#answers tr.page-mark").count() == 0, f"{tag} в ленте чата подсветки нет")
        check("null" not in view.inner_text() and "undefined" not in view.inner_text(), f"{tag} в тексте страницы нет служебных слов")
        page.locator("#drawer").screenshot(path=f"{OUT}/{tag}-pageview.png")
        sw = page.evaluate("document.documentElement.scrollWidth")
        check(sw <= width, f"{tag} нет горизонтальной прокрутки страницы ({sw})")
        page.click("#panel-close")
        page.wait_for_selector("#drawer.is-open", state="detached") if False else page.wait_for_function("!document.querySelector('#drawer').classList.contains('is-open')")
        check(page.evaluate("document.activeElement === document.querySelector('#answers .page-toggle')"), f"{tag} фокус вернулся к ссылке на страницу")
        page.close()
    browser.close()
print("ERRORS:", errors)
sys.exit(1 if errors else 0)
