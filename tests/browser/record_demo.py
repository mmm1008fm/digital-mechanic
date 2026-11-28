"""Запись запасного ролика показа одним проходом, без склеек: экраны стенда с подписями шагов.

Нужен сервер с пустой базой. Ролик пишется в формате WebM в указанный каталог, длительность около двух минут.

    DIGITAL_MECHANIC_DB=/tmp/dm/dm.sqlite3 uv run --locked uvicorn app.main:app --port 8000
    uv run --with playwright python tests/browser/record_demo.py http://127.0.0.1:8000 /tmp/demo-video

Третий аргумент, если задан, заменяет подпись про данные в первом и последнем кадре.
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "demo-video")
DATA_NOTE = sys.argv[3] if len(sys.argv) > 3 else "Данные учебные."
PAUSE = 2800

CAPTION = """
(text) => {
  let box = document.getElementById('demo-caption');
  if (!box) {
    box = document.createElement('div');
    box.id = 'demo-caption';
    box.style.cssText = 'position:fixed;left:50%;top:14px;transform:translateX(-50%);width:max-content;max-width:1100px;'
      + 'background:#111;color:#fff;font:600 20px/1.35 Arial,sans-serif;padding:10px 18px;'
      + 'border-radius:12px;z-index:2147483647;text-align:center;pointer-events:none';
    document.body.append(box);
  }
  // Подпись остаётся поверх открытого окна узла: окно живёт в верхнем слое браузера.
  const dialog = document.querySelector('dialog[open]');
  (dialog || document.body).append(box);
  box.textContent = text;
}
"""


def say(page, text, pause=PAUSE):
    page.evaluate(CAPTION, text)
    page.wait_for_timeout(pause)


def go(page, route):
    page.evaluate(f"location.hash = '{route}'")
    page.wait_for_timeout(700)


def show(page, selector):
    page.locator(selector).first.scroll_into_view_if_needed()
    page.wait_for_timeout(500)


def ask(page, text):
    before = page.locator("#answers .answer").count()
    page.locator("#question").type(text, delay=35)
    page.wait_for_timeout(300)
    page.click("#ask-form button[type=submit]")
    page.wait_for_function(f"document.querySelectorAll('#answers .answer').length > {before}", timeout=60000)
    page.locator("#answers .answer").last.scroll_into_view_if_needed()
    page.wait_for_timeout(500)


with sync_playwright() as p:
    browser = p.chromium.launch()
    context = browser.new_context(
        viewport={"width": 1280, "height": 720}, record_video_dir=str(OUT), record_video_size={"width": 1280, "height": 720},
        color_scheme="light",
    )
    page = context.new_page()
    page.goto(BASE + "/#/")
    page.wait_for_selector("#session:not([disabled])")
    page.wait_for_selector("#hero .engine-dot")
    say(page, f"Цифровой механик: разбор акустической диагностики двигателя. {DATA_NOTE}", 3400)
    say(page, "Главный экран: машина и проверка, схема двигателя по его модели и чат помощника.", 3200)

    page.locator("#hero .engine-dot").first.click()
    page.wait_for_selector("#part-dialog[open]")
    say(page, "Красная точка на узле из вероятных причин: что это, в чём может быть проблема, что делать.", 4200)
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)

    go(page, "#/result")
    say(page, "Заключение по записи звука открывается из строки под схемой.", 2600)
    page.select_option("#session", "demo-session-001")
    page.wait_for_selector(".status-normal")
    say(page, "Проверка без отклонений: понятный статус, заявка не предлагается.", 3000)
    page.select_option("#session", "demo-session-003")
    page.wait_for_selector(".status-retry")
    say(page, "Сбой записи: вывода о двигателе нет, вопросы и заявка закрыты. Только «повторите запись».", 3600)
    page.select_option("#session", "demo-session-002")
    page.wait_for_selector(".status-anomaly")
    say(page, "Отклонение: это кандидат на неисправность, а не подтверждённый дефект.", 3000)
    show(page, "#scr-result .citation")
    say(page, "Риски, причины и проверки — дословные выдержки из руководства этого двигателя, со страницей.", 3600)
    page.locator("#scr-result .page-toggle").first.click()
    page.locator("#scr-result .page-view").first.wait_for()
    show(page, "#scr-result .page-view")
    say(page, "Страница руководства открывается прямо под выдержкой, нужное место подсвечено.", 3600)

    go(page, "#/")
    page.wait_for_selector("#question:not([disabled])")
    say(page, "Чат помощника на главном экране: вопрос своими словами, можно голосом.", 2400)
    ask(page, "Какой зазор впускного клапана?")
    say(page, "Ответ короткой фразой: число, единица, условие. Ниже строка с номером страницы руководства.", 3200)
    page.locator("#answers .answer").last.locator(".chat-sources > summary").click()
    page.wait_for_timeout(600)
    page.locator("#answers .answer").last.locator(".chat-sources").scroll_into_view_if_needed()
    say(page, "Источники раскрываются: дословная выдержка и ссылка на страницу PDF.", 3400)
    ask(page, "Зазор впускного клапана 0,45 мм, это нормально?")
    say(page, "Механик называет свой замер. Он сравнивается с допуском из руководства.", 4000)
    ask(page, "какой зозор выпускнова клапона")
    say(page, "Опечатки с телефона не мешают.", 3000)
    ask(page, "Какой ресурс турбокомпрессора до капремонта?")
    say(page, "Источника в руководстве нет — помощник отказывает и не подставляет число от себя.", 4000)

    go(page, "#/order")
    page.get_by_role("button", name="Подготовить заявку").click()
    page.wait_for_selector("text=Черновик заявки, версия 1")
    page.locator("#preview-comment").type("стук слышен на холодную", delay=35)
    page.click("text=Сохранить изменения")
    page.wait_for_selector("text=Черновик заявки, версия 2")
    say(page, "Заявка в ТОиР: сначала черновик с замечанием механика. В ТОиР пока ничего не ушло.", 3600)
    page.click("#confirm-button")
    page.wait_for_selector(".request-id")
    show(page, ".request-id")
    say(page, "Заявка создаётся только после явного подтверждения. Повтор не создаёт вторую.", 3600)

    go(page, "#/more")
    page.wait_for_selector("#scr-more .row")
    say(page, "Всё остальное в одном пункте «Ещё»: заключение, заявка, история, парк, проверка качества.", 3200)

    go(page, "#/history")
    page.wait_for_selector("#hist-list li")
    say(page, "История машины: как менялся звук двигателя от проверки к проверке.", 3400)

    go(page, "#/nodes")
    page.get_by_role("button", name="Объёмный вид").wait_for()
    page.get_by_role("button", name="Объёмный вид").click()
    page.wait_for_timeout(1800)
    say(page, "Объёмный вид: условная модель по числу цилиндров, её можно крутить пальцем и мышью.", 4200)

    page.goto(BASE + "/fleet.html")
    page.wait_for_selector(".quality-row")
    say(page, "Парк для главного механика: сверху машины, которым нужно решение, с причиной.", 3600)

    page.goto(BASE + "/quality.html")
    page.wait_for_selector("[data-split=holdout] .quality-row", timeout=60000)
    show(page, "[data-split=holdout]")
    say(page, "Качество ответов: эталон вопросов прогоняется тем же кодом, что отвечает механику. Промахи показаны.", 4200)
    say(page, f"{DATA_NOTE} Стенд: 194-87-25-215.sslip.io:2099", 3400)

    video = page.video
    context.close()
    browser.close()
    print("VIDEO", video.path())
