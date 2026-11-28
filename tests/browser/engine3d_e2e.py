"""Объёмный вид двигателя на экране «Где искать неисправность»: кнопка, модель или текст о неподдержке, возврат к схеме.

Запуск: python tests/browser/engine3d_e2e.py http://127.0.0.1:8000 [папка для снимков]
"""
import sys
import time

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else ""
UNSUPPORTED = "Объёмный вид не поддерживается этим устройством."
failures = 0


def check(name, ok, detail=""):
    global failures
    print(("OK   " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""))
    failures += 0 if ok else 1


def open_nodes(browser, w, h, **kwargs):
    page = browser.new_page(viewport={"width": w, "height": h}, **kwargs)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    return page, errors


def goto_nodes(page):
    page.goto(BASE + "/#/nodes")
    page.wait_for_selector("#scr-nodes .engine-dot", timeout=15000)
    page.wait_for_selector("#scr-nodes .e3d-toggle", timeout=5000)


with sync_playwright() as p:
    # Программный WebGL: в headless без видеокарты иначе проверялся бы только текст о неподдержке.
    browser = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    for label, w, h in (("телефон 390", 390, 844), ("широкий", 1440, 900)):
        page, errors = open_nodes(browser, w, h)
        requests = []
        page.on("request", lambda r: requests.append(r.url))
        goto_nodes(page)
        button = page.locator("#scr-nodes .e3d-toggle")
        check(f"{label}: кнопка «Объёмный вид» одна и под схемой", button.count() == 1 and button.inner_text() == "Объёмный вид"
              and button.bounding_box()["y"] >= page.locator("#topview").bounding_box()["y"])
        box = button.bounding_box()
        check(f"{label}: кнопка не ниже 48 px", box["height"] >= 48, str(box))
        check(f"{label}: шрифт кнопки 16 px Inter", button.evaluate(
            "e => { const s = getComputedStyle(e); return s.fontSize === '16px' && /Inter/.test(s.fontFamily); }"))
        check(f"{label}: three.js не грузится до нажатия", not any("three" in u or u.endswith("engine3d.js") for u in requests))

        button.click()
        page.wait_for_selector("#scr-nodes .e3d-view canvas, #scr-nodes .e3d-msg", timeout=15000)
        page.wait_for_function(
            "() => { const m = document.querySelector('#scr-nodes .e3d-msg'); "
            "return Boolean(document.querySelector('#scr-nodes .e3d-view canvas')) || Boolean(m && !/Загружаю/.test(m.textContent)); }",
            timeout=15000)
        time.sleep(0.8)
        canvas = page.locator("#scr-nodes .e3d-view canvas")
        if SHOTS:
            page.screenshot(path=f"{SHOTS}/engine3d-{w}x{h}.png")
        if canvas.count():
            cb = canvas.bounding_box()
            check(f"{label}: модель на экране, размер не нулевой", cb and cb["width"] > 200 and cb["height"] > 150, str(cb))
            check(f"{label}: модель помещается по ширине", cb["x"] >= 0 and cb["x"] + cb["width"] <= w + 0.5, str(cb))
            check(f"{label}: touch-action none только на canvas", canvas.evaluate("e => getComputedStyle(e).touchAction") == "none"
                  and page.evaluate("getComputedStyle(document.querySelector('.e3d')).touchAction") != "none")
            check(f"{label}: запасной тип рисуется рядным шестицилиндровым",
                  canvas.get_attribute("data-layout") == "inline6", str(canvas.get_attribute("data-layout")))
            check(f"{label}: на модели отмечены узлы из причин", int(canvas.get_attribute("data-marks") or 0) > 0)
            check(f"{label}: плотность точек не больше 2", canvas.evaluate("e => e.width / e.clientWidth") <= 2.01)
            check(f"{label}: three.js отдан со своего сервера", any(u.startswith(BASE) and "vendor/three.module.min.js" in u for u in requests)
                  and all(u.startswith(BASE) or u.startswith("data:") or u.startswith("blob:") for u in requests),
                  str([u for u in requests if not u.startswith(BASE)][:3]))
            # Картинка не пустая: на белом фоне есть серые детали.
            shot = canvas.screenshot()
            check(f"{label}: модель нарисована (кадр не пустой)", len(shot) > 6000, str(len(shot)))
            # Перетаскивание поворачивает модель: кадр меняется.
            time.sleep(0.2)
            page.mouse.move(cb["x"] + cb["width"] * 0.3, cb["y"] + cb["height"] * 0.5)
            page.mouse.down()
            page.mouse.move(cb["x"] + cb["width"] * 0.7, cb["y"] + cb["height"] * 0.4, steps=6)
            page.mouse.up()
            time.sleep(0.4)
            after = canvas.screenshot()
            time.sleep(0.6)
            check(f"{label}: перетаскивание поворачивает модель", after != shot)
            check(f"{label}: после касания модель стоит на месте", canvas.screenshot() == after)
        else:
            check(f"{label}: вместо модели текст о неподдержке", page.locator("#scr-nodes .e3d-msg").inner_text() == UNSUPPORTED,
                  page.locator("#scr-nodes .e3d-msg").inner_text())
        note = page.locator("#scr-nodes .e3d-note")
        check(f"{label}: подпись «Условная модель» видна", note.is_visible() and note.inner_text().startswith("Условная модель"))
        check(f"{label}: подпись серая 16 px", note.evaluate(
            "e => { const s = getComputedStyle(e); return s.fontSize === '16px' && s.color === 'rgb(85, 85, 85)'; }"))
        nb = note.bounding_box()
        check(f"{label}: поля подписи не меньше 16 px", nb["x"] >= 16 and nb["x"] + nb["width"] <= page.evaluate("innerWidth") - 16 + 0.5, str(nb))
        check(f"{label}: плоская схема скрыта, кнопка «Показать схему»",
              not page.locator("#topview").is_visible() and button.inner_text() == "Показать схему")
        check(f"{label}: кнопка под моделью не ниже 48 px", button.bounding_box()["height"] >= 48)
        check(f"{label}: нет прокрутки вбок", page.evaluate("document.documentElement.scrollWidth") <= w)

        # Уход на другой экран и обратно ничего не ломает.
        page.evaluate("location.hash = '#/'")
        time.sleep(0.3)
        page.evaluate("location.hash = '#/nodes'")
        time.sleep(0.4)
        # На главном объёмный вид стоит в панели и забирает единственный WebGL-контекст: здесь снова схема.
        check(f"{label}: на странице не больше одного canvas объёмного вида", page.locator(".e3d-view canvas").count() <= 1)
        if button.inner_text() == "Объёмный вид":
            check(f"{label}: после главного на экране узлов снова схема", page.locator("#topview .engine-wrap").is_visible())
            button.click()
            page.wait_for_selector("#scr-nodes .e3d-view canvas, #scr-nodes .e3d-msg", timeout=15000)
            time.sleep(0.4)
        check(f"{label}: после возврата на экран вид включается", note.is_visible())

        button.click()
        time.sleep(0.3)
        check(f"{label}: повторное нажатие возвращает схему", page.locator("#topview .engine-wrap").is_visible()
              and not page.locator("#scr-nodes .e3d-stage").is_visible() and button.inner_text() == "Объёмный вид")
        page.locator("#scr-nodes .engine-dot").first.click()
        page.wait_for_selector("#part-dialog[open]", timeout=4000)
        check(f"{label}: красная точка схемы открывает карточку узла", page.locator("#part-dialog[open]").count() == 1)
        page.keyboard.press("Escape")
        time.sleep(0.3)
        button.click()
        time.sleep(0.4)
        check(f"{label}: вид открывается второй раз", note.is_visible() and (canvas.count() == 0 or canvas.is_visible()))
        check(f"{label}: нет прокрутки вбок после всех нажатий", page.evaluate("document.documentElement.scrollWidth") <= w)
        check(f"{label}: без ошибок JS и консоли", not errors, "; ".join(errors[:2]))
        page.close()

    # Устройство без WebGL: текст вместо модели, страница цела, библиотека не качается.
    page, errors = open_nodes(browser, 390, 844)
    page.add_init_script(
        "const orig = HTMLCanvasElement.prototype.getContext;"
        "HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {"
        "  return /webgl/.test(kind) ? null : orig.call(this, kind, ...rest); };")
    requests = []
    page.on("request", lambda r: requests.append(r.url))
    goto_nodes(page)
    page.locator("#scr-nodes .e3d-toggle").click()
    page.wait_for_selector("#scr-nodes .e3d-msg", timeout=5000)
    check("без WebGL: текст о неподдержке", page.locator("#scr-nodes .e3d-msg").inner_text() == UNSUPPORTED)
    check("без WebGL: модели нет, библиотека не качается",
          page.locator("#scr-nodes .e3d-view canvas").count() == 0 and not any("three" in u for u in requests))
    check("без WebGL: подпись видна", page.locator("#scr-nodes .e3d-note").is_visible())
    page.locator("#scr-nodes .e3d-toggle").click()
    time.sleep(0.3)
    page.locator("#scr-nodes .engine-dot").first.click()
    page.wait_for_selector("#part-dialog[open]", timeout=4000)
    check("без WebGL: схема возвращается, точки нажимаются", page.locator("#part-dialog[open]").count() == 1)
    check("без WebGL: без ошибок JS и консоли", not errors, "; ".join(errors[:2]))
    page.close()

    # «Уменьшить движение»: модель не вращается сама.
    page, errors = open_nodes(browser, 390, 844, reduced_motion="reduce")
    goto_nodes(page)
    page.locator("#scr-nodes .e3d-toggle").click()
    page.wait_for_selector("#scr-nodes .e3d-view canvas, #scr-nodes .e3d-msg", timeout=15000)
    time.sleep(1.0)
    canvas = page.locator("#scr-nodes .e3d-view canvas")
    if canvas.count():
        first = canvas.screenshot()
        time.sleep(0.8)
        check("уменьшить движение: модель не вращается сама", canvas.screenshot() == first)
        canvas.focus()
        page.keyboard.press("ArrowRight")
        time.sleep(0.4)
        check("уменьшить движение: стрелки поворачивают модель", canvas.screenshot() != first)
    check("уменьшить движение: без ошибок JS и консоли", not errors, "; ".join(errors[:2]))
    page.close()
    browser.close()

print("ИТОГ:", "ошибок нет" if not failures else f"ошибок {failures}")
sys.exit(1 if failures else 0)
