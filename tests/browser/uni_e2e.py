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
    # Программный WebGL: без него в headless объёмный вид в панели не проверить.
    browser = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    for label, w, h in (("телефон 360", 360, 740), ("телефон 390", 390, 844), ("широкий", 1440, 900)):
        page = browser.new_page(viewport={"width": w, "height": h})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.goto(BASE + "/")
        page.wait_for_selector("#question:not([disabled])", timeout=20000)
        page.wait_for_selector("#hero .engine-dot", state="attached", timeout=20000)
        page.wait_for_selector("#p3d-flat", timeout=20000)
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
        check(f"{label}: на главном сначала плоская схема, «Схема» выбрана",
              page.locator("#hero .engine-wrap img").is_visible() and page.get_attribute("#p3d-flat", "aria-pressed") == "true"
              and not page.locator("#p3d .e3d-stage").is_visible())
        page.click("#p3d-3d")
        page.wait_for_selector("#p3d .e3d-view canvas", timeout=20000)
        time.sleep(0.4)
        view = box(page, "#p3d .e3d-view")
        check(f"{label}: «3D» показывает объёмный вид вместо схемы",
              page.locator("#p3d .e3d-view canvas").is_visible() and page.get_attribute("#p3d-3d", "aria-pressed") == "true"
              and not page.locator("#hero").is_visible())
        check(f"{label}: высота объёмного вида в меру", 150 <= view["height"] <= (h * 0.28 if phone else 300) + 1, str(view))
        check(f"{label}: кнопки переключателя не ниже 44 px",
              box(page, "#p3d-flat")["height"] >= 44 and box(page, "#p3d-3d")["height"] >= 44)
        check(f"{label}: подпись под объёмным видом",
              page.locator("#p3d .e3d-note").inner_text() == "Условная модель. Крутите пальцем, красные точки нажимаются.")
        check(f"{label}: на странице один canvas объёмного вида", page.locator(".e3d-view canvas").count() == 1)
        check(f"{label}: прежняя кнопка «Объёмный вид» спрятана", not page.locator("#uni-3d").is_visible())
        check(f"{label}: статус виден сразу", page.locator("#uni-status").is_visible()
              and len(page.locator("#uni-status").inner_text().strip()) > 3)
        chat, panel = box(page, "#scr-ask"), box(page, "#home")
        if phone:
            check(f"{label}: панель над чатом", panel["y"] < chat["y"], f"{panel} {chat}")
            check(f"{label}: «Подробнее» и строк панели на телефоне не видно", not page.locator(".uni-rows").is_visible()
                  and not page.locator("#uni-more").is_visible() and not page.locator("#uni-action").is_visible()
                  and not page.locator(".uni-fleet").is_visible())
            check(f"{label}: поле ввода на первом экране без прокрутки", box(page, "#question")["y"] + 48 <= h, str(box(page, "#question")))
            page.wait_for_selector("#answers .verdict-turn", timeout=10000)
            turn = page.locator("#answers .verdict-turn").inner_text()
            check(f"{label}: заключение и заявка доступны из первой реплики чата",
                  "Заключение подробно" in turn and "Перейти к заявке" in turn, turn[-200:])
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
        time.sleep(0.3)
        # Красная точка на объёмной модели: нажатие без перетаскивания открывает карточку узла.
        marks = page.evaluate("window.__e3dMarkers()")
        check(f"{label}: на объёмной модели есть красные точки", len(marks) > 0, str(marks))
        if marks:
            page.mouse.click(marks[0]["x"], marks[0]["y"])
            page.wait_for_selector("#part-dialog[open]", timeout=20000)
            check(f"{label}: красная точка объёмной модели открывает карточку своего узла",
                  page.get_attribute("#part-dialog", "data-part") == marks[0]["part"])
            page.keyboard.press("Escape")
            time.sleep(0.6)
        # Перетаскивание крутит модель и карточку не открывает.
        view = box(page, "#p3d .e3d-view")
        before = page.locator("#p3d .e3d-view canvas").screenshot()
        cx, cy = view["x"] + view["width"] / 2, view["y"] + view["height"] / 2
        page.mouse.move(cx, cy)
        page.mouse.down()
        page.mouse.move(cx + 70, cy + 10, steps=6)
        page.mouse.up()
        time.sleep(0.5)
        check(f"{label}: перетаскивание крутит модель и карточку не открывает",
              page.locator("#part-dialog[open]").count() == 0 and page.locator("#p3d .e3d-view canvas").screenshot() != before)
        # «Схема» возвращает плоскую схему с точками, точка открывает карточку.
        page.click("#p3d-flat")
        page.wait_for_selector("#hero .engine-dot", timeout=5000)
        check(f"{label}: «Схема» показывает плоскую схему с точками, объёмный вид убран",
              page.locator("#hero .engine-wrap img").is_visible() and page.locator("#hero .engine-dot").count() > 0
              and not page.locator("#p3d .e3d-stage").is_visible() and page.get_attribute("#p3d-flat", "aria-pressed") == "true")
        check(f"{label}: при «Схеме» поле ввода тоже на первом экране", (not phone) or box(page, "#question")["y"] + 48 <= h, str(box(page, "#question")))
        page.locator("#hero .engine-dot").first.click()
        page.wait_for_selector("#part-dialog[open]", timeout=5000)
        check(f"{label}: красная точка схемы открывает карточку узла", True)
        page.keyboard.press("Escape")
        time.sleep(0.6)
        page.click("#p3d-3d")
        page.wait_for_selector("#p3d .e3d-view canvas", timeout=10000)
        check(f"{label}: «3D» возвращает объёмный вид", page.locator("#p3d .e3d-view canvas").is_visible() and not page.locator("#hero").is_visible())

        if not phone:
            for href, screen in (("#/nodes", "#scr-nodes"), ("#/history", "#scr-history"), ("#/result", "#scr-result")):
                page.evaluate("location.hash = '#/'")
                time.sleep(0.3)
                page.locator(f'.uni-rows .row[href="{href}"]').click()
                page.wait_for_selector(screen, state="visible", timeout=10000)
                check(f"{label}: строка панели открывает {href}", page.evaluate("location.hash") == href)
                check(f"{label}: с экрана {href} есть возврат к чату", page.locator(f"{screen} .icon-btn.square").is_visible())
        # Объёмный вид на экране узлов забирает единственный WebGL-контекст, по возвращении он снова у панели.
        page.evaluate("location.hash = '#/nodes'")
        page.wait_for_selector("#scr-nodes .e3d-toggle", timeout=10000)
        page.click("#scr-nodes .e3d-toggle")
        page.wait_for_selector("#scr-nodes .e3d-view canvas", timeout=15000)
        time.sleep(0.3)
        check(f"{label}: на экране узлов объёмный вид включается, canvas на странице один", page.locator(".e3d-view canvas").count() == 1)
        page.evaluate("location.hash = '#/'")
        page.wait_for_selector("#p3d .e3d-view canvas", timeout=15000)
        time.sleep(0.3)
        check(f"{label}: после возврата на главный объёмный вид снова в панели, canvas один", page.locator(".e3d-view canvas").count() == 1)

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
    page.wait_for_selector("#p3d .e3d-view canvas", timeout=20000)
    page.click("#p3d-flat")
    page.wait_for_selector("#hero .engine-dot", timeout=20000)
    time.sleep(0.5)
    fig, wrap = box(page, "#hero"), box(page, "#hero .engine-wrap")
    check("ноутбук 1280×720: схема в панели целиком, не обрезана", fig["height"] >= wrap["height"] - 1 and wrap["height"] > 150, f"{fig} {wrap}")
    page.close()

    # Устройство без WebGL: по умолчанию «Схема», «3D» показывает текст, ошибок в консоли нет.
    page = browser.new_page(viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    requests = []
    page.on("request", lambda r: requests.append(r.url))
    page.add_init_script(
        "const orig = HTMLCanvasElement.prototype.getContext;"
        "HTMLCanvasElement.prototype.getContext = function (kind, ...rest) {"
        "  return /webgl/.test(kind) ? null : orig.call(this, kind, ...rest); };")
    page.goto(BASE + "/")
    page.wait_for_selector("#hero .engine-dot", timeout=20000)
    time.sleep(2.0)
    check("без WebGL: по умолчанию «Схема» с точками", page.get_attribute("#p3d-flat", "aria-pressed") == "true"
          and page.locator("#hero .engine-dot").first.is_visible() and not any("three" in u for u in requests))
    page.click("#p3d-3d")
    page.wait_for_selector("#p3d .e3d-msg", timeout=5000)
    check("без WebGL: «3D» показывает текст о неподдержке",
          page.locator("#p3d .e3d-msg").inner_text() == "Объёмный вид не поддерживается этим устройством.")
    page.click("#p3d-flat")
    page.locator("#hero .engine-dot").first.click()
    page.wait_for_selector("#part-dialog[open]", timeout=5000)
    check("без WebGL: схема возвращается, точка открывает карточку", True)
    check("без WebGL: без ошибок JS и консоли", not errors, "; ".join(errors[:2]))
    page.close()

    # «Уменьшить движение»: модель в панели сама не вращается.
    page = browser.new_page(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
    page.goto(BASE + "/")
    page.wait_for_selector("#p3d .e3d-view canvas", timeout=20000)
    time.sleep(1.0)
    first = page.locator("#p3d .e3d-view canvas").screenshot()
    time.sleep(0.8)
    check("уменьшить движение: модель в панели не вращается сама", page.locator("#p3d .e3d-view canvas").screenshot() == first)
    page.close()
    browser.close()

print("ИТОГ:", "ошибок нет" if not failures else f"ошибок {failures}")
sys.exit(1 if failures else 0)
