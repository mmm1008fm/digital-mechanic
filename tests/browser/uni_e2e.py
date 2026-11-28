"""Единый экран стенда: слева чат, справа панель; на телефоне панель над чатом.

Запуск: python tests/browser/uni_e2e.py http://127.0.0.1:8000
"""
import sys
import time

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
failures = 0
TONES = {"demo-session-001": "ok", "demo-session-002": "warn", "demo-session-003": "muted"}


def check(name, ok, detail=""):
    global failures
    print(("OK   " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""))
    failures += 0 if ok else 1


def box(page, selector):
    return page.locator(selector).first.bounding_box()


with sync_playwright() as p:
    browser = p.chromium.launch()
    for label, w, h in (("телефон 360", 360, 740), ("телефон 390", 390, 844), ("широкий", 1440, 900)):
        page = browser.new_page(viewport={"width": w, "height": h})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/")
        page.wait_for_selector("#question:not([disabled])", timeout=20000)
        page.wait_for_selector("#hero .engine-dot", timeout=20000)
        time.sleep(0.5)
        phone = w < 1100
        check(f"{label}: единый вид включён по умолчанию", page.evaluate("document.body.classList.contains('uni')"))
        check(f"{label}: нет нижнего меню", not page.locator(".pill").is_visible())
        check(f"{label}: нет прокрутки вбок", page.evaluate("document.documentElement.scrollWidth") <= w)
        check(f"{label}: в шапке машина и выбор проверки",
              page.locator("#uni-chat-head #vehicle-value").is_visible() and page.locator("#uni-chat-head #session-pick").is_visible()
              and page.locator("#uni-chat-head #vehicle-pick").is_visible())
        check(f"{label}: в шапке явная кнопка «Получить результат диагностики»",
              page.locator("#uni-get").is_visible() and box(page, "#uni-get")["height"] >= 48)
        with page.expect_response(lambda r: "/sessions/" in r.url and r.request.method == "GET", timeout=10000):
            page.click("#uni-get")
        check(f"{label}: кнопка запрашивает результат у сервера", True)
        time.sleep(0.6)
        check(f"{label}: схема двигателя с красными точками видна на главном",
              page.locator("#hero .engine-wrap img").is_visible() and page.locator("#hero .engine-dot").count() > 0)
        check(f"{label}: статус виден сразу", page.locator("#uni-status").is_visible()
              and len(page.locator("#uni-status").inner_text().strip()) > 3)
        chat, panel = box(page, "#scr-ask"), box(page, "#home")
        if phone:
            check(f"{label}: панель над чатом", panel["y"] < chat["y"], f"{panel} {chat}")
            check(f"{label}: строки панели свёрнуты до «Подробнее»", not page.locator(".uni-rows").is_visible()
                  and page.locator("#uni-more").is_visible())
            check(f"{label}: поле ввода на первом экране без прокрутки", box(page, "#question")["y"] + 48 <= h, str(box(page, "#question")))
            page.click("#uni-more")
            time.sleep(0.3)
            check(f"{label}: «Подробнее» раскрывает строки и действие", page.locator(".uni-rows").is_visible()
                  and page.locator("#uni-more").get_attribute("aria-expanded") == "true")
            page.click("#uni-more")
        else:
            check(f"{label}: чат слева, панель справа", chat["x"] < panel["x"] and panel["x"] > w * 0.55, f"{chat} {panel}")
            check(f"{label}: чат шире панели", chat["width"] > panel["width"])
            check(f"{label}: строки панели видны", page.locator(".uni-rows .row:visible").count() == 4)

        for session, tone in TONES.items():
            page.select_option("#session", session)
            page.wait_for_function(f"document.body.dataset.tone === '{tone}'", timeout=10000)
            time.sleep(0.4)
            color = page.evaluate("getComputedStyle(document.getElementById('scr-ask')).backgroundColor")
            check(f"{label}: фон чата по исходу ({session}: {tone})", color not in ("rgba(0, 0, 0, 0)", "rgb(255, 255, 255)"), color)
        colors = set()
        for session in TONES:
            page.select_option("#session", session)
            time.sleep(0.5)
            colors.add(page.evaluate("getComputedStyle(document.getElementById('scr-ask')).backgroundColor"))
        check(f"{label}: три исхода дают три разных фона", len(colors) == 3, str(colors))
        page.select_option("#session", "demo-session-002")
        page.wait_for_function("document.body.dataset.tone === 'warn'")

        page.fill("#question", "Какой зазор впускного клапана?")
        page.click("#ask-form button[type=submit]")
        page.wait_for_selector("#answers .answer", timeout=20000)
        check(f"{label}: вопрос с главного получает ответ с числом",
              "0,25–0,30" in page.locator("#answers .answer").last.locator(".bubble-bot").inner_text())
        check(f"{label}: после ответа нет прокрутки вбок", page.evaluate("document.documentElement.scrollWidth") <= w)

        page.evaluate("window.scrollTo(0, 0)")
        page.locator("#hero .engine-dot").first.click()
        page.wait_for_selector("#part-dialog[open]", timeout=5000)
        check(f"{label}: красная точка открывает карточку узла", True)
        page.keyboard.press("Escape")
        time.sleep(0.6)

        if phone:
            page.click("#uni-more")
        for href, screen in (("#/nodes", "#scr-nodes"), ("#/history", "#scr-history"), ("#/result", "#scr-result")):
            page.evaluate("location.hash = '#/'")
            time.sleep(0.3)
            if phone and not page.locator(".uni-rows").is_visible():
                page.click("#uni-more")
            page.locator(f'.uni-rows .row[href="{href}"]').click()
            page.wait_for_selector(screen, state="visible", timeout=10000)
            check(f"{label}: строка панели открывает {href}", page.evaluate("location.hash") == href)
            check(f"{label}: с экрана {href} есть возврат к чату", page.locator(f"{screen} .icon-btn.square").is_visible())
        page.evaluate("location.hash = '#/'")
        time.sleep(0.3)
        if phone and not page.locator("#uni-3d").is_visible():
            page.click("#uni-more")
        page.click("#uni-3d")
        page.wait_for_selector("#scr-nodes .e3d-stage:not([hidden])", timeout=10000)
        check(f"{label}: «Объёмный вид» с главного открывает модель", page.evaluate("location.hash") == "#/nodes")

        for query, cls in (("?simple=1", "simple"), ("?full=1", None)):
            page.goto(BASE + "/" + query)
            page.wait_for_selector("#session:not([disabled])", timeout=20000)
            classes = page.evaluate("[...document.body.classList]")
            check(f"{label}: прежний вид {query} открывается", "uni" not in classes and (cls is None or cls in classes), str(classes))
        check(f"{label}: без ошибок JS", not errors, "; ".join(errors[:2]))
        page.close()
    # Невысокий экран ноутбука: схема в панели не обрезается.
    page = browser.new_page(viewport={"width": 1280, "height": 720})
    page.goto(BASE + "/")
    page.wait_for_selector("#hero .engine-dot", timeout=20000)
    time.sleep(0.5)
    fig, wrap = box(page, "#hero"), box(page, "#hero .engine-wrap")
    check("ноутбук 1280×720: схема в панели целиком, не обрезана", fig["height"] >= wrap["height"] - 1 and wrap["height"] > 150, f"{fig} {wrap}")
    page.close()
    browser.close()

print("ИТОГ:", "ошибок нет" if not failures else f"ошибок {failures}")
sys.exit(1 if failures else 0)
