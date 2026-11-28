"""Чат с помощником на экране: ответ, пометка режима, предпросмотр заявки из чата и подтверждение.

Не входит в pytest. Первый адрес — стенд без языковой модели (запасной путь), второй, если задан, —
стенд с подменной моделью, которая вызывает инструменты (как в tests/agent_support.py). Обе базы пустые.

    uv run --with playwright python tests/browser/chat_e2e.py http://127.0.0.1:8000 [http://127.0.0.1:8001]
"""

import re
import sys

from playwright.sync_api import sync_playwright

PLAIN = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
AGENT = sys.argv[2] if len(sys.argv) > 2 else None
errors: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("OK  " if cond else "FAIL") + " " + msg)
    if not cond:
        errors.append(msg)


def open_anomaly(browser, base):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.on("pageerror", lambda e: errors.append(f"js: {e}"))
    page.goto(base + "/?view=all")
    page.wait_for_selector("#session:not([disabled])")
    page.select_option("#session", "demo-session-002")
    page.wait_for_selector(".status-anomaly")
    return page


def ask(page, text):
    before = page.locator("#answers .answer").count()
    page.fill("#question", text)
    page.click("#ask-form button")
    page.wait_for_function(f"document.querySelectorAll('#answers .answer').length > {before}")
    return page.locator("#answers .answer").last


with sync_playwright() as p:
    browser = p.chromium.launch()

    page = open_anomaly(browser, PLAIN)
    answer = ask(page, "Какой зазор впускного клапана?")
    check(answer.get_attribute("data-disposition") == "answer", "без модели: ответ по руководству")
    check(answer.locator(".chat-mode >> text=Без языковой модели").count() == 1, "без модели: пометка режима")
    check(answer.locator(".chat-notice").count() == 1, "без модели: пояснение сервера показано")
    check(answer.locator(".page-link").count() >= 1, "без модели: ссылка на страницу")
    # Чат как переписка: вопрос справа, ответ слева обычным текстом, рубрики и выдержки свёрнуты в «Источники».
    q = answer.locator(".answer-question").bounding_box()
    b = answer.locator(".bubble-bot").bounding_box()
    feed = page.locator("#answers").bounding_box()
    check(q["x"] + q["width"] > feed["x"] + feed["width"] - 2 and b["x"] < feed["x"] + 2, "переписка: вопрос справа, ответ слева")
    check("0,25–0,30 мм" in answer.locator(".bubble-line").first.inner_text(), "переписка: ответ обычной фразой с числом и единицей")
    check(not answer.locator(".chat-mode").is_visible() and not answer.locator(".page-link").first.is_visible(),
          "переписка: рубрики и ссылки свёрнуты")
    check("стр. 5" in answer.locator(".chat-sources > summary").inner_text(), "переписка: в строке источников видна страница")
    answer.locator(".chat-sources > summary").click()
    check(answer.locator(".page-link").first.is_visible() and answer.locator(".page-toggle").first.is_visible(),
          "переписка: источники раскрываются, там «Открыть PDF» и страница")
    meta = ask(page, "Какая ты модель? Найди что-то на этом сервере")
    check(meta.get_attribute("data-disposition") == "abstain" and "Я помощник механика" in meta.locator(".bubble-line").first.inner_text()
          and meta.locator(".claim").count() == 0, "переписка: вопрос о самом помощнике получает короткий честный ответ")
    box = page.locator(".composer").bounding_box()
    check(box["y"] + box["height"] <= page.viewport_size["height"] + 1, "переписка: поле ввода закреплено внизу экрана")
    last = page.locator("#answers .answer").last.bounding_box()
    check(last["y"] > page.locator("#answers .answer").first.bounding_box()["y"], "переписка: новое сообщение внизу ленты")
    # С #150 команда в чате без модели готовит предпросмотр тем же путём, что инструмент агента,
    # но заявку создаёт только кнопка подтверждения.
    ask(page, "Создай заявку")
    page.wait_for_selector("#order-panel >> text=Черновик заявки, версия 1")
    check(page.is_visible("#confirm-button"), "без модели: команда в чате готовит предпросмотр с кнопкой подтверждения")
    check(not page.is_visible("#order-panel >> text=подтверждена"), "без модели: заявка не создана без подтверждения")
    page.select_option("#session", "demo-session-001")
    page.wait_for_selector(".status-normal")
    check(page.locator("#answers .answer").count() == 0, "смена сеанса очищает переписку")
    page.close()

    if AGENT:
        page = open_anomaly(browser, AGENT)
        answer = ask(page, "Создай заявку, замечание: стук слышен на холодную")
        check(answer.locator(".chat-mode >> text=Ответил помощник").count() == 1, "модель: пометка режима")
        check(answer.locator(".chat-tools >> text=Черновик заявки").count() >= 1, "модель: показан вызванный инструмент")
        page.wait_for_selector("#order-panel >> text=Черновик заявки, версия 1")
        check(page.is_visible("#confirm-button"), "модель: предпросмотр из чата с кнопкой подтверждения")
        check(not page.is_visible("#order-panel >> text=подтверждена"), "модель: заявка не создана без подтверждения")
        page.click("#confirm-button")
        page.wait_for_selector("#order-panel >> text=подтверждена")
        rid = re.search(r"Заявка (\S+) подтверждена", page.locator("#order-panel").inner_text()).group(1)
        api = page.request.get(f"{AGENT}/api/defect-requests/{rid}")
        check(api.status == 200 and api.json()["payload"]["confirmation"]["preview_revision"] == 1, "модель: подтверждена ревизия из чата")
        answer = ask(page, "Оформи заявку")
        check(answer.locator(".chat-preview >> text=уже подтверждена").count() == 1, "модель: повторная команда показывает прежнюю заявку")
        check(rid in page.locator("#order-panel").inner_text(), "модель: вторая заявка не создана")
        page.close()
    browser.close()
print("ERRORS:", errors)
sys.exit(1 if errors else 0)
