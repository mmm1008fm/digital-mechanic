"""Страница парка: группы, причина, история проверок и переход к разбору.

Первый адрес — стенд с синтетическим парком из tests/test_fleet_api.py (шесть машин), второй,
если задан, — обычный учебный стенд с одной машиной.

    uv run --with playwright python tests/browser/fleet_e2e.py http://127.0.0.1:8001 [http://127.0.0.1:8000] /tmp/shots
"""

import sys

from playwright.sync_api import sync_playwright

FLEET = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001"
DEMO = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2].startswith("http") else None
OUT = sys.argv[-1] if len(sys.argv) > 2 and not sys.argv[-1].startswith("http") else "."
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
        page.goto(FLEET + "/fleet.html")
        page.wait_for_selector("#fleet-items .quality-row")
        counts = {tile.get_attribute("data-group"): tile.locator("strong").inner_text() for tile in page.locator(".fleet-tile").all()}
        check(counts == {"quarantine": "2", "attention": "3", "no_data": "0", "ready": "1"}, f"{tag} группы и числа {counts}")
        rows = page.locator("#fleet-items .quality-row")
        check(rows.count() == 6 and rows.first.get_attribute("data-group") == "quarantine", f"{tag} шесть машин, карантин первым")
        check("F03" in rows.first.inner_text() or "оценка" in rows.first.inner_text(), f"{tag} у машины видна причина и последняя проверка")
        ready = page.locator("#fleet-items .quality-row[data-group=ready]")
        check(ready.count() == 1 and not ready.first.is_visible(), f"{tag} готовая машина скрыта, пока не выбрана её группа")
        page.click(".fleet-tile[data-group=ready]")
        check(ready.first.is_visible(), f"{tag} нажатие на плитку готовых открывает их")
        page.click(".fleet-tile[data-group=ready]")
        page.click(".fleet-tile[data-group=attention]")
        check(page.locator("#fleet-items .quality-row").count() == 3 and "Требует внимания: 3" in page.inner_text("#fleet-title"), f"{tag} отбор по группе")
        page.click(".fleet-tile[data-group=attention]")
        check(page.locator("#fleet-items .quality-row").count() == 6, f"{tag} повторное нажатие снимает отбор")
        growing = page.locator("[data-vehicle=GROWING]")
        growing.locator("text=Показать историю").click()
        growing.locator(".fleet-history li").first.wait_for()
        check(growing.locator(".fleet-history li").count() == 4, f"{tag} история: четыре проверки")
        page.screenshot(path=f"{OUT}/{tag}-fleet.png", full_page=True)
        sw = page.evaluate("document.documentElement.scrollWidth")
        check(sw <= width, f"{tag} нет горизонтальной прокрутки ({sw})")
        page.locator("[data-vehicle=CRITICAL] >> text=Открыть заключение").click()
        page.wait_for_selector(".status-anomaly")
        check(page.input_value("#vehicle") == "CRITICAL" and page.input_value("#session") == "CRITICAL-2", f"{tag} ссылка открыла нужную машину и сеанс")
        # В едином виде парк открывается ссылкой «Все машины парка» в панели. На телефоне панель сокращена до
        # статуса и объёмного вида (просьба заказчика), ссылки там нет: парк открывается по адресу fleet.html.
        page.evaluate("location.hash = '#/'")
        if width >= 1100:
            page.click(".uni-fleet")
            page.wait_for_selector("#fleet-items .quality-row")
            check(page.url.endswith("/fleet.html"), f"{tag} с экрана механика есть путь обратно в парк")
        else:
            check(not page.locator(".uni-fleet").is_visible(), f"{tag} на телефоне ссылка на парк в панели спрятана")
        page.close()
    if DEMO:
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda e: errors.append(f"js: {e}"))
        page.goto(DEMO + "/fleet.html")
        page.wait_for_selector("#fleet-items .quality-row")
        check(page.locator("#fleet-items .quality-row").count() == 1, "учебный стенд: одна машина в сводке")
        page.close()
    browser.close()
print("ERRORS:", errors)
sys.exit(1 if errors else 0)
