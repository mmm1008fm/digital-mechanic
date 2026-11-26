"""Запись запасного ролика показа: сценарий docs/demo.md с подписями шагов.

Нужен сервер с пустой базой. Ролик пишется в формате WebM в указанный каталог.

    DIGITAL_MECHANIC_DB=/tmp/dm/dm.sqlite3 uv run --locked uvicorn app.main:app --port 8000
    uv run --with playwright python tests/browser/record_demo.py http://127.0.0.1:8000 /tmp/demo-video
"""

import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else "demo-video")
PAUSE = 2600

CAPTION = """
(text) => {
  let box = document.getElementById('demo-caption');
  if (!box) {
    box = document.createElement('div');
    box.id = 'demo-caption';
    box.style.cssText = 'position:fixed;left:50%;bottom:18px;transform:translateX(-50%);max-width:1000px;'
      + 'background:rgba(20,30,26,.94);color:#fff;font:600 20px/1.35 system-ui,sans-serif;padding:12px 20px;'
      + 'border-radius:12px;z-index:9999;text-align:center;box-shadow:0 6px 24px rgba(0,0,0,.35);pointer-events:none';
    document.body.append(box);
  }
  box.textContent = text;
}
"""


def say(page, text, pause=PAUSE):
    page.evaluate(CAPTION, text)
    page.wait_for_timeout(pause)


def show(page, selector):
    page.locator(selector).first.scroll_into_view_if_needed()
    page.wait_for_timeout(500)


def ask(page, text, by_chip=False):
    before = page.locator("#answers .answer").count()
    show(page, "#ask-panel")
    if by_chip:
        page.locator("#hints .hint-chip", has_text=text).first.click()
    else:
        page.locator("#question").type(text, delay=45)
        page.wait_for_timeout(400)
        page.click("#ask-form button[type=submit]")
    page.wait_for_function(f"document.querySelectorAll('#answers .answer').length > {before}")
    show(page, "#answers .answer")


with sync_playwright() as p:
    browser = p.chromium.launch()
    context = browser.new_context(
        viewport={"width": 1280, "height": 720}, record_video_dir=str(OUT), record_video_size={"width": 1280, "height": 720},
        color_scheme="light",
    )
    page = context.new_page()
    page.goto(BASE + "/")
    page.wait_for_selector("#session:not([disabled])")
    say(page, "Цифровой механик: разбор акустической диагностики двигателя. Данные учебные.", 3200)

    page.select_option("#session", "demo-session-001")
    page.wait_for_selector(".status-normal")
    say(page, "Сеанс без отклонений: понятный статус, заявка не предлагается.")

    page.select_option("#session", "demo-session-003")
    page.wait_for_selector(".status-retry")
    say(page, "Сбой записи: заключения о двигателе нет, вопросы и заявка закрыты. Только «повторите запись».", 3400)

    page.select_option("#session", "demo-session-002")
    page.wait_for_selector(".status-anomaly")
    page.wait_for_selector("#hints .hint-chip")
    say(page, "Отклонение: наблюдение диагностики отдельно, это кандидат, а не подтверждённый дефект.", 3200)
    show(page, ".claim >> nth=1")
    say(page, "Причины и проверки — дословные выдержки из руководства этого двигателя, каждая со страницей.", 3600)

    ask(page, "Какой зазор впускного клапана?", by_chip=True)
    say(page, "Готовый вопрос одним нажатием. Ответ — строка таблицы с единицей и условием.", 3000)
    page.locator("#answers .answer .page-toggle").first.click()
    page.locator("#answers .answer .page-view table").first.wait_for()
    show(page, "#answers .answer .page-view")
    say(page, "Страница руководства прямо под ответом: таблица целиком, нужная строка подсвечена.", 3800)

    ask(page, "Зазор впускного клапана 0,45 мм, это нормально?", by_chip=True)
    say(page, "Механик называет измеренное значение. Сервер сравнивает его с допуском: выше на 0,15 мм.", 4200)

    ask(page, "Какой зазр выпускного клапана?")
    say(page, "Опечатки с телефона не мешают. Ответ начинается с того, как понят вопрос.", 3800)

    ask(page, "Какое давление впрыска форсунок?")
    say(page, "Источника в руководстве нет — помощник отказывает и не подставляет число от похожего двигателя.", 3800)

    show(page, "#order-panel")
    page.click("text=Сформировать предпросмотр")
    page.wait_for_selector("text=Предпросмотр, версия 1")
    page.locator("#preview-comment").type("стук слышен на холодную", delay=40)
    page.click("text=Обновить предпросмотр")
    page.wait_for_selector("text=Предпросмотр, версия 2")
    show(page, "#order-panel")
    say(page, "Заявка на дефектовку: предпросмотр с замечанием механика. В ТОиР пока ничего не ушло.", 3600)
    page.click("#confirm-button")
    page.wait_for_selector("#order-panel >> text=подтверждена")
    show(page, "#order-panel")
    say(page, "Заявка создаётся только после явного подтверждения. Повтор не создаёт вторую.", 3600)

    page.goto(BASE + "/quality.html")
    page.wait_for_selector("[data-split=holdout] .quality-row")
    say(page, "Честные цифры: эталон вопросов прогоняется тем же кодом, что отвечает механику.", 3600)
    show(page, "[data-split=holdout]")
    say(page, "Отложенная часть: 5 из 6, критических ошибок нет. Промах показан первым, с причиной.", 4200)
    say(page, "Эталон и руководства учебные, моторист их не проверял. Стенд: 194-87-25-215.sslip.io:2099", 3600)

    video = page.video
    context.close()
    browser.close()
    print("VIDEO", video.path())
