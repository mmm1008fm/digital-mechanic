"""Простой вид стенда: чат на главном, выбор машины строкой, схема с точками, остальное в «Ещё».

Запуск: python tests/browser/simple_e2e.py http://127.0.0.1:8000
"""
import sys
import time

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
failures = 0


def check(name, ok, detail=""):
    global failures
    print(("OK   " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""))
    failures += 0 if ok else 1


with sync_playwright() as p:
    browser = p.chromium.launch()
    for label, w, h in (("телефон 360", 360, 740), ("телефон 390", 390, 844), ("широкий", 1440, 900)):
        page = browser.new_page(viewport={"width": w, "height": h})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/?simple=1")
        page.wait_for_selector("#question:not([disabled])", timeout=20000)
        page.wait_for_selector("#hero .engine-dot", timeout=20000)
        phone = w < 1100
        check(f"{label}: чат открыт на главном, поле ввода видно", page.locator("#question").is_visible()
              and page.locator(".composer").is_visible())
        check(f"{label}: выбор машины и проверки виден", page.locator("#vehicle-pick").is_visible() and page.locator("#session-pick").is_visible())
        check(f"{label}: схема с красными точками на главном", page.locator("#hero .engine-dot").count() > 0)
        check(f"{label}: из разделов на главном только строка заключения",
              page.locator(".home .rows .row:visible").count() == 1 and not page.locator("#home-main").is_visible())
        check(f"{label}: нет прокрутки вбок", page.evaluate("document.documentElement.scrollWidth") <= w)
        chat = page.locator("#ask-panel").bounding_box()
        check(f"{label}: чат занимает не меньше 40 % высоты экрана", chat["height"] >= h * 0.4, str(chat))
        if phone:
            items = [a.inner_text().strip() for a in page.locator(".pill a:visible").all()]
            check(f"{label}: внизу три пункта: Чат, Двигатель, Ещё", items == ["Чат", "Двигатель", "Ещё"], str(items))

        page.fill("#question", "Привет")
        page.click("#ask-form button[type=submit]")
        page.wait_for_selector("#answers .answer", timeout=20000)
        hello = page.locator("#answers .answer").last.locator(".bubble-line").first.inner_text()
        check(f"{label}: на «Привет» живой ответ с примерами, без «не нашлось»", hello.startswith("Здравствуйте") and "не нашлось" not in hello, hello)
        page.fill("#question", "Какой зазор впускного клапана?")
        page.click("#ask-form button[type=submit]")
        page.wait_for_function("document.querySelectorAll('#answers .answer').length >= 2", timeout=20000)
        check(f"{label}: вопрос с главного получает ответ с числом",
              "0,25–0,30" in page.locator("#answers .answer").last.locator(".bubble-bot").inner_text())

        page.evaluate("window.scrollTo(0, 0)")
        page.locator("#hero .engine-dot").first.click()
        page.wait_for_selector("#part-dialog[open]", timeout=5000)
        check(f"{label}: красная точка на главном открывает карточку узла", True)
        page.keyboard.press("Escape")
        time.sleep(0.6)

        page.goto(BASE + "/?simple=1#/more")
        page.wait_for_selector("#scr-more .row", timeout=10000)
        titles = [t.inner_text() for t in page.locator("#scr-more .row-title").all()]
        check(f"{label}: в «Ещё» заключение, двигатель, заявка, история, парк, качество, полный вид",
              titles == ["Заключение", "Двигатель", "Заявка в ТОиР", "История проверок", "Все машины парка",
                         "Проверка качества ответов", "Полный вид"], str(titles))
        check(f"{label}: строки «Ещё» не ниже 48 px", all(r.bounding_box()["height"] >= 48 for r in page.locator("#scr-more .row").all()))
        for href, screen in (("#/result", "#scr-result"), ("#/order", "#scr-order"), ("#/history", "#scr-history"), ("#/nodes", "#scr-nodes")):
            page.goto(BASE + "/?simple=1#/more")
            page.locator(f'#scr-more .row[href="{href}"]').click()
            page.wait_for_selector(screen, state="visible", timeout=10000)
            check(f"{label}: «Ещё» открывает {href}", page.evaluate("location.hash") == href)

        page.goto(BASE + "/?full=1")
        page.wait_for_selector("#session:not([disabled])", timeout=20000)
        time.sleep(1)
        check(f"{label}: полный вид по ?full=1 возвращает главное действие и разделы",
              page.locator("#home-main").is_visible() and page.locator(".home .rows .row:visible").count() == 5)
        check(f"{label}: без ошибок JS", not errors, "; ".join(errors[:2]))
        page.close()
    browser.close()

print("ИТОГ:", "ошибок нет" if not failures else f"ошибок {failures}")
sys.exit(1 if failures else 0)
