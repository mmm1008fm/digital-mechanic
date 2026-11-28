"""Единый экран: вердикт человеческим языком первой репликой чата и источники значками.

Запуск: python tests/browser/plain_e2e.py http://127.0.0.1:8000
"""
import re
import sys
import time

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else None
failures = 0
CASES = (("demo-session-002", "отклонение", "warn"), ("demo-session-001", "норма", "ok"), ("demo-session-003", "сбой записи", "muted"))
FIRST = "#answers > *:first-child"


def check(name, ok, detail=""):
    global failures
    print(("OK   " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""))
    failures += 0 if ok else 1


def pick(page, session, result):
    page.select_option("#session", session)
    page.wait_for_selector(f'#answers > .verdict-turn[data-result="{result}"]', state="attached", timeout=20000)


def ask(page, text):
    before = page.locator("#answers .answer").count()
    page.fill("#question", text)
    page.click("#ask-form button[type=submit]")
    page.wait_for_function(f"document.querySelectorAll('#answers .answer').length > {before}", timeout=20000)
    return page.locator("#answers .answer").last


with sync_playwright() as p:
    browser = p.chromium.launch()
    for label, w, h in (("телефон 390", 390, 844), ("широкий", 1440, 900)):
        page = browser.new_page(viewport={"width": w, "height": h})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/")
        page.wait_for_selector("#session:not([disabled])", state="attached", timeout=20000)
        check(f"{label}: по умолчанию открыт единый вид", page.evaluate("document.body.classList.contains('uni')"))
        for session, name, tone in CASES:
            pick(page, session, session.replace("session", "result"))
            first = page.locator(FIRST)
            cls = first.get_attribute("class") or ""
            check(f"{label}, {name}: первая реплика в ленте это вердикт", "verdict-turn" in cls and "answer" not in cls.split(), cls)
            check(f"{label}, {name}: тон {tone} на реплике и на body",
                  first.get_attribute("data-tone") == tone and page.evaluate("document.body.dataset.tone") == tone,
                  str(first.get_attribute("data-tone")))
            title = first.locator(".verdict-title").text_content().strip()
            check(f"{label}, {name}: в первой строке нет номеров пунктов и кодов",
                  bool(title) and not re.search(r"\d+\.\d+\.?", title) and not re.search(r"[A-Z0-9]+_[A-Z0-9_]+", title)
                  and not re.search(r"[A-Z]{2,}", title), title)
            whole = first.text_content()
            check(f"{label}, {name}: во всей реплике нет кодов вида DEMO_…", not re.search(r"[A-Z][A-Z0-9]*_[A-Z0-9_]+", whole), whole)
            check(f"{label}, {name}: есть ссылка на подробное заключение", first.locator('a[href="#/result"]').count() == 1)
            check(f"{label}, {name}: вердиктов в ленте ровно один", page.locator("#answers .verdict-turn").count() == 1)
            check(f"{label}, {name}: вердикт виден", first.is_visible())
            if tone == "muted":
                check(f"{label}, {name}: поля вопроса нет, вопросы по такой записи недоступны", not page.locator("#question").is_visible())
        check(f"{label}: смена проверки пересоздаёт вердикт, старого нет",
              page.locator('#answers .verdict-turn[data-result="demo-result-002"]').count() == 0)

        pick(page, "demo-session-002", "demo-result-002")
        first = page.locator(FIRST)
        text = first.inner_text()
        check(f"{label}, отклонение: вердикт виден", first.is_visible())
        check(f"{label}, отклонение: есть «Что не так» и «Что сделать» списком",
              "Что не так" in text and "Что сделать" in text and first.locator(".verdict-todo li").count() in (1, 2), text)
        check(f"{label}, отклонение: уверенность модели второй фразой", "Модель уверена на 61 %" in text, text)
        check(f"{label}, отклонение: причина словами руководства без номера пункта",
              "увеличенные тепловые зазоры клапанов" in text and "2.2" not in text, text)
        check(f"{label}, отклонение: есть переход к заявке", first.locator('a[href="#/order"]').count() == 1)

        answer = ask(page, "Какой зазор впускного клапана?")
        chip = answer.locator(".src-chip")
        check(f"{label}: под ответом значок источника со страницей", chip.count() >= 1 and "с. 5" in chip.first.inner_text(),
              chip.first.inner_text() if chip.count() else "значков нет")
        check(f"{label}: значок ведёт на страницу PDF в новой вкладке",
              "#page=5" in (chip.first.get_attribute("href") or "") and chip.first.get_attribute("target") == "_blank",
              str(chip.first.get_attribute("href")))
        check(f"{label}: значки не повторяются", len({c.inner_text() for c in chip.all()}) == chip.count())
        box = chip.first.bounding_box()
        style = chip.first.evaluate("e => { const s = getComputedStyle(e); return [s.borderTopWidth, s.borderTopLeftRadius, s.fontSize, s.color]; }")
        check(f"{label}: значок не ниже 32 px, рамка 1 px, радиус 16 px, текст от 14 до 16 px цвета #555",
              box["height"] >= 32 and style[0] == "1px" and style[1] == "16px" and 14 <= float(style[2][:-2]) <= 16
              and style[3] == "rgb(85, 85, 85)", f"{box} {style}")
        check(f"{label}: значок не выходит за экран", box["x"] >= 0 and box["x"] + box["width"] <= w, str(box))
        check(f"{label}: раскрывающегося блока источников не видно", not answer.locator("details.chat-sources").is_visible())
        ask(page, "Какой зазор выпускного клапана?")
        check(f"{label}: вердикт остаётся первым после двух вопросов",
              "verdict-turn" in (page.locator(FIRST).get_attribute("class") or "")
              and page.locator("#answers .verdict-turn").count() == 1 and page.locator("#answers .answer").count() == 2)
        check(f"{label}: нет прокрутки вбок", page.evaluate("document.documentElement.scrollWidth") <= w,
              str(page.evaluate("document.documentElement.scrollWidth")))
        if SHOTS:
            page.locator("#answers .answer").first.scroll_into_view_if_needed()
            page.screenshot(path=f"{SHOTS}/plain-{w}.png")
        pick(page, "demo-session-001", "demo-result-001")
        check(f"{label}: при смене проверки лента очищена, вердикт новый",
              page.locator("#answers > *").count() == 1 and page.locator(FIRST).get_attribute("data-tone") == "ok")

        page.goto(BASE + "/?simple=1")
        page.wait_for_selector("#question:not([disabled])", timeout=20000)
        page.select_option("#session", "demo-session-002")
        page.wait_for_selector(".status-anomaly", state="attached", timeout=20000)
        answer = ask(page, "Какой зазор впускного клапана?")
        check(f"{label}: в простом виде вердикт-реплики нет", page.locator(".verdict-turn").count() == 0)
        check(f"{label}: в простом виде источники раскрывающимся блоком, значков не видно",
              answer.locator("details.chat-sources > summary").is_visible() and not answer.locator(".src-chip").first.is_visible())
        check(f"{label}: без ошибок JS", not errors, "; ".join(errors[:2]))
        page.close()
    # Запись принята с помехами (signal_quality=warning): предупреждение видно в первой реплике и в статусе панели.
    import json as _json
    import re as _re

    def noisy(route, request):
        response = route.fetch()
        try:
            data = response.json()
        except Exception:
            route.fulfill(response=response)
            return
        if isinstance(data, dict) and isinstance(data.get("diagnostic"), dict) and data["diagnostic"].get("audio_quality"):
            data["diagnostic"]["audio_quality"]["reason_code"] = "NEURODVS_SIGNAL_WARNING"
        route.fulfill(response=response, body=_json.dumps(data), headers={**response.headers, "content-type": "application/json"})

    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.route(_re.compile(r".*/api/vehicles/[^/]+/sessions/[^/?]+$"), noisy)
    page.goto(BASE + "/")
    page.wait_for_selector("#answers .verdict-turn", timeout=20000)
    time.sleep(0.8)
    turn = page.locator("#answers .verdict-turn").inner_text()
    print(("OK   " if "с помехами" in turn else "FAIL ") + "помехи: предупреждение в первой реплике чата")
    status = page.locator("#uni-status").inner_text()
    print(("OK   " if "с помехами" in status else "FAIL ") + "помехи: предупреждение рядом со статусом в панели")
    failures += ("с помехами" not in turn) + ("с помехами" not in status)
    page.close()
    browser.close()

print("ИТОГ:", "ошибок нет" if not failures else f"ошибок {failures}")
sys.exit(1 if failures else 0)
