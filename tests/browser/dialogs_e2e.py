"""Окна стенда: одно за раз, крестик, Escape, клик мимо, фон не прокручивается, окно помещается в экран.

Запуск: python tests/browser/dialogs_e2e.py http://127.0.0.1:8000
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


def open_dot(page, i=0):
    page.locator("#scr-nodes .engine-dot").nth(i).click()
    page.wait_for_selector("#part-dialog[open]", timeout=4000)
    time.sleep(0.3)


with sync_playwright() as p:
    browser = p.chromium.launch()
    for label, w, h in (("телефон 360", 360, 740), ("телефон 390", 390, 844), ("широкий", 1440, 900)):
        page = browser.new_page(viewport={"width": w, "height": h})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/#/nodes")
        page.wait_for_selector("#scr-nodes .engine-dot", timeout=15000)
        dots = page.locator("#scr-nodes .engine-dot").count()
        check(f"{label}: на схеме есть точки", dots > 0, str(dots))

        page.evaluate("window.scrollTo(0, 120)")
        open_dot(page, 0)
        zoom = page.evaluate("getComputedStyle(document.querySelector('#scr-nodes .engine-wrap')).transform")
        check(f"{label}: схема приближена к узлу при открытой карточке", zoom.startswith("matrix(1.9"), zoom)
        check(f"{label}: приближение не даёт прокрутки вбок", page.evaluate("document.documentElement.scrollWidth") <= w)
        box = page.locator("#part-dialog").bounding_box()
        check(f"{label}: окно в пределах экрана", box and box["x"] >= 0 and box["y"] >= 0
              and box["x"] + box["width"] <= w + 0.5 and box["y"] + box["height"] <= h + 0.5, str(box))
        check(f"{label}: у окна крестик 48 px", page.locator("#part-dialog .engine-card-x").bounding_box()["height"] >= 48)
        y0 = page.evaluate("scrollY")
        page.mouse.wheel(0, 600)
        time.sleep(0.3)
        check(f"{label}: фон под окном не прокручивается", page.evaluate("scrollY") == y0)
        body = page.locator("#part-dialog .engine-card-body")
        check(f"{label}: текст прокручивается внутри окна", body.evaluate("e => getComputedStyle(e).overflowY") == "auto")

        if dots > 1:
            # Второе нажатие при открытом окне невозможно мимо затемнения, поэтому закрываем и открываем другое.
            page.keyboard.press("Escape")
            open_dot(page, 1)
            check(f"{label}: открыто одно окно", page.locator("dialog[open]").count() == 1)
        check(f"{label}: окно одно в документе", page.locator("#part-dialog").count() == 1)

        page.keyboard.press("Escape")
        time.sleep(0.3)
        check(f"{label}: Escape закрывает", page.locator("#part-dialog[open]").count() == 0)
        time.sleep(0.6)
        check(f"{label}: после закрытия схема вернулась к обычному виду",
              page.evaluate("getComputedStyle(document.querySelector('#scr-nodes .engine-wrap')).transform") == "none")
        check(f"{label}: после закрытия фон снова прокручивается",
              page.evaluate("getComputedStyle(document.documentElement).overflow") != "hidden")

        open_dot(page, 0)
        page.locator("#part-dialog .engine-card-x").click()
        time.sleep(0.3)
        check(f"{label}: крестик закрывает", page.locator("#part-dialog[open]").count() == 0)
        check(f"{label}: фокус вернулся на точку", page.evaluate("document.activeElement.classList.contains('engine-dot')"))

        open_dot(page, 0)
        page.mouse.click(5, 5)
        time.sleep(0.3)
        check(f"{label}: клик мимо закрывает", page.locator("#part-dialog[open]").count() == 0)

        page.goto(BASE + "/#/")
        page.evaluate("location.hash = '#/nodes'")
        page.wait_for_selector("#scr-nodes .engine-dot", timeout=15000)
        open_dot(page, 0)
        page.go_back()
        time.sleep(0.5)
        check(f"{label}: «Назад» браузера закрывает окно", page.locator("#part-dialog[open]").count() == 0)
        page.goto(BASE + "/#/nodes")
        open_dot(page, 0)
        page.evaluate("location.hash = '#/order'")
        time.sleep(0.5)
        check(f"{label}: переход на другой экран закрывает окно", page.locator("#part-dialog[open]").count() == 0)
        check(f"{label}: после перехода кнопки нажимаются",
              page.locator("#scr-order button:visible, #order-panel button:visible").first.is_enabled())
        check(f"{label}: без ошибок JS", not errors, "; ".join(errors[:2]))
        page.close()
    # При «уменьшить движение» карточка открывается сразу, схема не двигается.
    page = browser.new_page(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
    page.goto(BASE + "/#/nodes")
    page.wait_for_selector("#scr-nodes .engine-dot", timeout=15000)
    page.locator("#scr-nodes .engine-dot").first.click()
    time.sleep(0.15)
    check("уменьшить движение: карточка открыта сразу", page.locator("#part-dialog[open]").count() == 1)
    check("уменьшить движение: схема не приближается",
          page.evaluate("getComputedStyle(document.querySelector('#scr-nodes .engine-wrap')).transform") == "none")
    page.close()
    browser.close()

print("ИТОГ:", "ошибок нет" if not failures else f"ошибок {failures}")
sys.exit(1 if failures else 0)
