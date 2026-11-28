"""Графики результата диагностики: два графика на реальных оценках сервиса, без выдуманных вероятностей причин.

Запуск: python tests/browser/charts_e2e.py http://127.0.0.1:8000 [каталог для снимков]
"""
import json
import sys
import urllib.request

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else None
VEHICLE = "demo-vehicle-01"
failures = 0


def check(name, ok, detail=""):
    global failures
    print(("OK   " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""))
    failures += 0 if ok else 1


def api(path):
    with urllib.request.urlopen(BASE + path, timeout=20) as response:
        return json.load(response)


def plain(text):
    return " ".join(text.replace(" ", " ").split())


def choose(page, session_id):
    try:
        page.select_option("#session", session_id, force=True, timeout=5000)
    except Exception:
        page.evaluate(
            "(id) => { const s = document.getElementById('session'); s.value = id; s.dispatchEvent(new Event('change', { bubbles: true })); }",
            session_id)
    page.wait_for_function(
        "(id) => typeof state !== 'undefined' && state.view && state.view.diagnostic.session_id === id", arg=session_id, timeout=20000)
    page.wait_for_selector("#charts #chart-past svg", timeout=20000)
    page.wait_for_function(
        "(id) => { const s = document.querySelector('#chart-past svg'); return s && /Выбрана проверка/.test(s.getAttribute('aria-label')) "
        "&& (document.querySelector('#chart-now svg') || document.querySelector('#chart-no-scores')); }", arg=session_id, timeout=20000)
    page.wait_for_timeout(250)


history = api(f"/api/vehicles/{VEHICLE}/history")["checks"]
scored_total = sum(1 for c in history if isinstance(c.get("anomaly_score"), (int, float)))

with sync_playwright() as p:
    browser = p.chromium.launch()
    for label, w, h in (("телефон 390", 390, 844), ("широкий 1440", 1440, 900)):
        page = browser.new_page(viewport={"width": w, "height": h})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/#/result")
        page.wait_for_selector("#session option[value='demo-session-002']", state="attached", timeout=20000)
        for session_id, kind in (("demo-session-002", "отклонение"), ("demo-session-001", "норма"), ("demo-session-003", "сбой записи")):
            name = f"{label}, {kind}"
            choose(page, session_id)
            diagnostic = api(f"/api/vehicles/{VEHICLE}/sessions/{session_id}")["diagnostic"]
            charts = page.locator("#charts")
            check(f"{name}: блок графиков виден", charts.is_visible())
            check(f"{name}: блок стоит перед #result-body и не внутри него", page.evaluate(
                "() => { const c = document.getElementById('charts'), b = document.getElementById('result-body');"
                " return c.nextElementSibling === b && !b.contains(c); }"))
            text = plain(charts.inner_text())
            svg_text = plain(" ".join(page.locator("#charts svg text").all_text_contents()))
            labels = [a or "" for a in page.locator("#charts svg").evaluate_all("els => els.map(e => e.getAttribute('aria-label'))")]
            roles = page.locator("#charts svg[role=img]").count()
            failed = diagnostic["anomaly_score"] is None
            if failed:
                check(f"{name}: столбиков нет", page.locator("#charts .chart-bar").count() == 0 and page.locator("#chart-now svg").count() == 0)
                check(f"{name}: строка про отсутствие оценок", "Оценок нет: запись не принята" in text, text)
                check(f"{name}: линия истории остаётся, SVG с описанием", len(labels) == 1 and roles == 1 and all(labels), str(labels))
                check(f"{name}: текущая проверка подписана «без оценки»", "эта проверка без оценки" in svg_text, svg_text)
            else:
                check(f"{name}: два SVG с role=img и aria-label", len(labels) == 2 and roles == 2 and all(labels), str(labels))
                check(f"{name}: подписи столбиков", "Отличие звука от нормы" in svg_text and "Уверенность модели" in svg_text, svg_text)
                check(f"{name}: два столбика, главный выделен", page.locator("#charts .chart-bar").count() == 2
                      and page.locator("#charts .chart-bar-main").count() == 1)
                score = f"{diagnostic['anomaly_score']:.2f}".replace(".", ",")
                percent = f"{round(diagnostic['confidence'] * 100)} %"
                shown_score = plain(page.locator("#charts [data-value=anomaly]").text_content())
                shown_percent = plain(page.locator("#charts [data-value=confidence]").text_content())
                check(f"{name}: отличие от нормы совпадает с API ({score})", shown_score == score, shown_score)
                check(f"{name}: уверенность совпадает с API ({percent})", shown_percent == percent, shown_percent)
                check(f"{name}: значения есть в текстовом описании", score in plain(labels[0]) and percent in plain(labels[0]), labels[0])
                check(f"{name}: текущая точка подписана значением", f"эта проверка {score}" in svg_text, svg_text)
                main = page.locator("#charts .chart-bar-main").bounding_box()
                track = page.locator("#chart-now svg rect").first.bounding_box()
                share = main["width"] / track["width"]
                check(f"{name}: длина главного столбика соответствует значению", abs(share - diagnostic["anomaly_score"]) < 0.02, f"{share:.3f}")
            check(f"{name}: подпись «граница нормы»", "граница нормы" in svg_text and page.locator("#chart-past .chart-limit").count() == 1, svg_text)
            check(f"{name}: точек линии столько же, сколько проверок с оценкой ({scored_total})",
                  page.locator("#chart-past .chart-dot").count() == scored_total, str(page.locator("#chart-past .chart-dot").count()))
            check(f"{name}: проверки без оценки показаны пустыми кружками и в легенде",
                  page.locator("#chart-past .chart-gap").count() == len(history) - scored_total
                  and f"без оценки: {len(history) - scored_total}" in text, text)
            check(f"{name}: текущая проверка выделена", page.locator("#chart-past .chart-current").count() == 1)
            check(f"{name}: строка про отсутствие вероятностей по причинам",
                  "не отдаёт вероятности по отдельным причинам и спектр записи" in text, text)
            check(f"{name}: нет прокрутки вбок", page.evaluate("document.documentElement.scrollWidth") <= w,
                  str(page.evaluate("document.documentElement.scrollWidth")))
            sizes = page.locator("#charts svg text").evaluate_all("els => els.map(e => parseFloat(getComputedStyle(e).fontSize) * (e.getBoundingClientRect().height / e.getBBox().height))")
            check(f"{name}: подписи графиков не мельче 14 px на экране", all(s >= 13.9 for s in sizes), str(sizes))
            box = charts.bounding_box()
            inside = page.locator("#charts svg text").evaluate_all(
                "els => els.every(e => { const r = e.getBoundingClientRect(), c = document.getElementById('charts').getBoundingClientRect();"
                " return r.left >= c.left - 1 && r.right <= c.right + 1; })")
            check(f"{name}: подписи не выходят за блок", inside and box["width"] <= w, str(box))
            check(f"{name}: содержимое #result-body на месте", page.locator("#result-body .status, #result-body [class*=status-]").count() > 0)
            if SHOTS and session_id == "demo-session-002":
                page.evaluate("window.scrollTo(0, 0)")
                page.screenshot(path=f"{SHOTS}/charts-{w}.png", full_page=True)
            if SHOTS and session_id == "demo-session-003":
                page.screenshot(path=f"{SHOTS}/charts-{w}-fail.png", full_page=True)
        check(f"{label}: нет ошибок JS", not errors, "; ".join(errors))
        page.close()
    browser.close()

print("ИТОГ:", "все проверки пройдены" if not failures else f"сбоев: {failures}")
sys.exit(1 if failures else 0)
