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
    return page.locator("#answers .answer").first


with sync_playwright() as p:
    browser = p.chromium.launch()

    page = open_anomaly(browser, PLAIN)
    answer = ask(page, "Какой зазор впускного клапана?")
    check(answer.get_attribute("data-disposition") == "answer", "без модели: ответ по руководству")
    check(answer.locator(".chat-mode >> text=Без языковой модели").count() == 1, "без модели: пометка режима")
    check(answer.locator(".chat-notice").count() == 1, "без модели: пояснение сервера показано")
    check(answer.locator(".page-link").count() >= 1, "без модели: ссылка на страницу")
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
