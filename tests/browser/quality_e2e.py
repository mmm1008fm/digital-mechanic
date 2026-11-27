"""Страница качества: живой прогон эталона, плитки, промахи первыми, ссылки на страницы.

    uv run --with playwright python tests/browser/quality_e2e.py http://127.0.0.1:8000 /tmp/shots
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
    browser = p.chromium.launch(executable_path="/home/tim/.cache/ms-playwright/chromium-1140/chrome-linux/chrome", args=["--no-sandbox"])
    for width, tag in [(1280, "wide"), (375, "narrow")]:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda e: errors.append(f"js: {e}"))
        page.goto(BASE + "/")
        page.click("text=Качество ответов")
        page.wait_for_selector("[data-split=holdout] .quality-row")
        check("не проверял" in page.inner_text("#quality-scope"), f"{tag} оговорка об учебном эталоне видна")
        tune = page.locator("[data-split=tune]")
        check(tune.locator("[data-tile=answer] strong").inner_text() == "18 из 18", f"{tag} настройка: ответы 18 из 18")
        check(tune.locator("[data-tile=critical] strong").inner_text() == "0 из 22", f"{tag} настройка: критических ошибок нет")
        holdout = page.locator("[data-split=holdout]")
        check(holdout.locator("[data-tile=answer] strong").inner_text() == "5 из 6", f"{tag} отложенная: ответы 5 из 6")
        check(holdout.locator("[data-tile=answer]").get_attribute("class").endswith("tile-miss"), f"{tag} неполная плитка выделена")
        first = holdout.locator(".quality-row").first
        check(first.get_attribute("data-ok") == "false" and first.get_attribute("data-case") in {"G17", "G25"}, f"{tag} промах показан первым")
        check("ожидалось «" in first.inner_text() and "получено «" in first.inner_text(), f"{tag} у промаха названа причина")
        link = tune.locator(".quality-row .page-link").first.get_attribute("href")
        r = page.request.get(BASE + link.split("#")[0])
        check(r.status == 200 and r.headers.get("content-type") == "application/pdf", f"{tag} ссылка из ответа открывает PDF")
        page.click("#quality-run")
        page.wait_for_function("document.getElementById('quality-status').textContent.startsWith('Прогон выполнен')")
        check(page.locator(".quality-row").count() == 31, f"{tag} повторный прогон: 31 вопрос")
        sw = page.evaluate("document.documentElement.scrollWidth")
        check(sw <= width, f"{tag} нет горизонтальной прокрутки ({sw})")
        page.screenshot(path=f"{OUT}/{tag}-quality.png", full_page=False)
        page.close()
    browser.close()
print("ERRORS:", errors)
sys.exit(1 if errors else 0)
