"""Панель единого экрана: крупный статус, мини-график истории, одна кнопка по исходу проверки.

Запуск: python tests/browser/panel_e2e.py http://127.0.0.1:8000
"""
import re
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
failures = 0

CASES = (
    ("demo-session-002", "отклонение", "anomaly", "Отклонение",
     "Отличие звука от нормы 0,73 из 1. Модель уверена на 61 %.", ("Создать заявку", "#/order", "button primary", 56)),
    ("demo-session-001", "норма", "normal", "Норма",
     "Отличие звука от нормы 0,07 из 1. Модель уверена на 82 %.", None),
    ("demo-session-003", "сбой записи", "retry", "Сбой записи",
     "Вывода о двигателе нет. Запишите звук заново.", ("Как повторить запись", "#/result", "button", 48)),
)


def check(name, ok, detail=""):
    global failures
    print(("OK   " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""))
    failures += 0 if ok else 1


def text(page, selector):
    return " ".join((page.locator(selector).text_content() or "").split())


def choose(page, session):
    # На телефоне выбор проверки может быть скрыт раскладкой: тогда значение ставится без проверки видимости.
    try:
        page.select_option("#session", session, force=True, timeout=5000)
    except Exception:
        page.evaluate("""(v) => { const s = document.getElementById('session'); s.value = v;
            s.dispatchEvent(new Event('change', { bubbles: true })); }""", session)


with sync_playwright() as p:
    browser = p.chromium.launch()
    for label, w, h in (("телефон 390", 390, 844), ("широкий 1440", 1440, 900)):
        wide = w >= 1100
        page = browser.new_page(viewport={"width": w, "height": h})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/")
        page.wait_for_selector("#session:not([disabled])", state="attached", timeout=20000)
        check(f"{label}: единый экран включён", page.evaluate("document.body.classList.contains('uni')"))
        for session, title, kind, word, line, action in CASES:
            name = f"{label}, {title}"
            choose(page, session)
            try:
                page.wait_for_function(
                    "([k, s]) => document.querySelector('#uni-status').dataset.state === k"
                    " && typeof state !== 'undefined' && state.view && state.view.diagnostic.session_id === s",
                    arg=[kind, session], timeout=20000)
                page.wait_for_function("document.querySelector('#uni-history').textContent.trim() !== ''", timeout=20000)
            except Exception as error:  # дальше проверки покажут, чего именно не хватает
                check(f"{name}: панель дождалась проверки", False, str(error).splitlines()[0])
            page.wait_for_timeout(300)
            status = text(page, "#uni-status")
            check(f"{name}: data-state равен {kind}", page.get_attribute("#uni-status", "data-state") == kind,
                  str(page.get_attribute("#uni-status", "data-state")))
            check(f"{name}: слово статуса «{word}»", text(page, "#uni-status .uni-status-word") == word, status)
            check(f"{name}: строка под статусом", line in text(page, "#uni-status .uni-status-line"), status)
            check(f"{name}: в статусе нет служебных кодов", not re.search(r"DEMO_|[A-Z]{2,}_[A-Z]", status), status)
            buttons = page.locator("#uni-action a, #uni-action button")
            if action is None:
                check(f"{name}: кнопки действия нет", buttons.count() == 0 and text(page, "#uni-action") == "", text(page, "#uni-action"))
            else:
                caption, href, cls, min_height = action
                check(f"{name}: ровно одна кнопка", buttons.count() == 1, str(buttons.count()))
                if buttons.count() == 1:
                    check(f"{name}: кнопка «{caption}» ведёт на {href}",
                          " ".join((buttons.first.text_content() or "").split()) == caption
                          and buttons.first.get_attribute("href") == href
                          and (buttons.first.get_attribute("class") or "").strip() == cls,
                          f"{buttons.first.text_content()} {buttons.first.get_attribute('href')} {buttons.first.get_attribute('class')}")
                    if wide:
                        box = buttons.first.bounding_box()
                        outer = page.locator("#uni-action").bounding_box()
                        check(f"{name}: кнопка видна и не ниже {min_height} px",
                              bool(box) and buttons.first.is_visible() and box["height"] >= min_height, str(box))
                        check(f"{name}: кнопка на всю ширину панели", bool(box) and bool(outer) and abs(box["width"] - outer["width"]) <= 1,
                              f"{box} {outer}")
            check(f"{name}: мини-график истории нарисован", page.locator("#uni-spark svg").count() == 1
                  and page.locator("#uni-spark svg .uni-spark-line").count() == 1)
            check(f"{name}: на графике есть граница нормы", page.locator("#uni-spark svg .uni-spark-limit").count() == 1)
            dots = page.locator("#uni-spark svg circle").count()
            check(f"{name}: точка выбранной проверки", dots == (0 if kind == "retry" else 1), str(dots))
            check(f"{name}: строка истории", text(page, "#uni-history") == "Проверок 5, с оценкой 2", text(page, "#uni-history"))
            check(f"{name}: строки узлов и руководства заполнены", text(page, "#uni-nodes") != "" and text(page, "#uni-manual") != "",
                  f"{text(page, '#uni-nodes')} | {text(page, '#uni-manual')}")
            if wide:
                check(f"{name}: статус виден", page.locator("#uni-status .uni-status-word").is_visible())
                size = page.evaluate("""() => {
                    const css = (s) => getComputedStyle(document.querySelector(s));
                    const word = css('#uni-status .uni-status-word'), line = css('#uni-status .uni-status-line'), dot = css('#uni-status .uni-status-dot');
                    return [word.fontSize, word.fontWeight, line.fontSize, dot.width, dot.backgroundColor].join(' ');
                }""")
                color = {"anomaly": "rgb(242, 182, 0)", "normal": "rgb(46, 125, 50)", "retry": "rgb(154, 154, 154)"}[kind]
                check(f"{name}: размеры и цвет индикатора", size == f"22px 600 16px 12px {color}", size)
                spark = page.locator("#uni-spark svg").bounding_box()
                check(f"{name}: мини-график виден, около 96×28", bool(spark) and 90 <= spark["width"] <= 100 and 24 <= spark["height"] <= 32, str(spark))
        check(f"{label}: нет прокрутки вбок", page.evaluate("document.documentElement.scrollWidth") <= w)
        check(f"{label}: без ошибок JS", not errors, "; ".join(errors[:2]))
        page.close()

        page = browser.new_page(viewport={"width": w, "height": h})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/?simple=1")
        page.wait_for_selector("#question:not([disabled])", timeout=20000)
        page.wait_for_timeout(800)
        check(f"{label}, простой вид: статус и кнопка панели не видны",
              not page.locator("#uni-status").is_visible() and not page.locator("#uni-action").is_visible())
        check(f"{label}, простой вид: статус и кнопка панели пусты",
              text(page, "#uni-status") == "" and text(page, "#uni-action") == "" and page.get_attribute("#uni-status", "data-state") is None
              and page.locator("#uni-spark svg").count() == 0 and text(page, "#uni-history") == "")
        check(f"{label}, простой вид: без ошибок JS", not errors, "; ".join(errors[:2]))
        page.close()
    browser.close()

print("ИТОГ:", "ошибок нет" if not failures else f"ошибок {failures}")
sys.exit(1 if failures else 0)
