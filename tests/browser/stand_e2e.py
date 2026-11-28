"""Сквозной путь механика на работающем стенде, без контрактного режима.

Проверяет настоящий сервер: учебный адаптер ML, базу руководств и хранилище
заявок. Не входит в pytest. Запуск при работающем сервере на чистой базе:

    uv run uvicorn app.main:app --port 8000
    uv run --with playwright python tests/browser/stand_e2e.py http://127.0.0.1:8000 /tmp/shots
"""

import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = sys.argv[2] if len(sys.argv) > 2 else "."
errors: list[str] = []


def check(cond: bool, msg: str) -> None:
    print(("OK  " if cond else "FAIL") + " " + msg)
    if not cond:
        errors.append(msg)


def ask(page, question: str) -> str:
    before = page.locator("#answers .answer").count()
    page.fill("#question", question)
    page.click("#ask-form button")
    page.wait_for_function(
        f"document.querySelectorAll('#answers .answer').length > {before}"
    )
    return (
        page.locator("#answers .answer").last.get_attribute("data-disposition") or ""
    )


with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, tag in [(1280, "wide"), (375, "narrow")]:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda e: errors.append(f"js: {e}"))
        page.goto(BASE + "/?view=all")
        page.wait_for_selector("#session:not([disabled])")
        check(not page.is_visible("#mode-badge"), f"{tag} без контрактного режима")

        page.select_option("#session", "demo-session-001")
        page.wait_for_selector(".status-normal")
        check(not page.is_visible("#order-panel"), f"{tag} норма: заявки нет")

        page.select_option("#session", "demo-session-003")
        page.wait_for_selector(".status-retry")
        check(
            not page.is_visible("#ask-panel") and not page.is_visible("#order-panel"),
            f"{tag} сбой: ни вопросов, ни заявки",
        )

        page.select_option("#session", "demo-session-002")
        page.wait_for_selector(".status-anomaly")
        claims = page.locator(".claim").count()
        check(claims >= 3, f"{tag} отклонение: утверждений {claims}")
        links = page.locator(".page-link")
        check(links.count() >= 1, f"{tag} есть ссылки на страницы")
        href = links.first.get_attribute("href") or ""
        check("#page=" in href, f"{tag} ссылка ведёт на страницу {href}")
        r = page.request.get(BASE + href.split("#")[0])
        check(
            r.status == 200 and r.headers.get("content-type") == "application/pdf",
            f"{tag} PDF открывается ({r.status})",
        )
        page.screenshot(path=f"{OUT}/{tag}-stand-anomaly.png", full_page=True)

        check(
            ask(page, "Какой зазор впускного клапана?") == "answer",
            f"{tag} вопрос с нормативом: ответ",
        )
        check(
            page.locator("#answers .answer").last.locator(".page-link").count() >= 1,
            f"{tag} ответ со ссылкой на страницу",
        )
        check(
            ask(page, "давление впрыска форсунок") in {"abstain", "clarify"},
            f"{tag} нет в руководстве: отказ или уточнение",
        )

        if tag == "narrow":
            # Тот же результат уже подтверждён на широком экране: вторая заявка не создаётся.
            # Экран либо сам показывает прежнюю заявку, либо отвечает отказом на предпросмотр.
            if page.is_visible("text=Подготовить заявку"):
                page.click("text=Подготовить заявку")
            page.wait_for_selector("#order-panel >> text=уже")
            check(
                not page.is_visible("#confirm-button"),
                f"{tag} повторная заявка по тому же результату не создаётся",
            )
        else:
            page.click("text=Подготовить заявку")
            page.wait_for_selector("text=Черновик заявки, версия 1")
            page.fill("#preview-comment", "стук слышен на холодную")
            page.click("text=Сохранить изменения")
            page.wait_for_selector("text=Черновик заявки, версия 2")
            # Правка только приоритета не должна стирать замечание из заявки.
            page.select_option("#preview-priority", "routine")
            page.click("text=Сохранить изменения")
            page.wait_for_selector("text=Черновик заявки, версия 3")
            check(
                page.is_visible(".preview-box >> text=стук слышен на холодную"),
                f"{tag} замечание остаётся после правки приоритета",
            )
            page.click("#confirm-button")
            page.wait_for_selector("#order-panel >> text=подтверждена")
            confirmed = re.compile(r"Номер заявки:\s*(\S+)")
            rid = confirmed.search(page.locator("#order-panel").inner_text()).group(1)
            page.click("text=Для инженера: данные заявки")
            if page.is_visible("text=Повторить подтверждение"):
                page.click("text=Повторить подтверждение")
                page.wait_for_selector("text=Повтор подтверждения вернул ту же заявку")
            else:
                # Экран без кнопки повтора: тот же номер должен вернуться после перезагрузки.
                page.reload()
                page.wait_for_selector("#session:not([disabled])")
                page.select_option("#session", "demo-session-002")
                page.wait_for_selector("#order-panel >> text=подтверждена")
            again = confirmed.search(page.locator("#order-panel").inner_text())
            check(
                again is not None and again.group(1) == rid,
                f"{tag} повтор сохраняет номер {rid}",
            )
            with page.expect_download() as d:
                page.click("text=Скачать JSON")
            payload = json.loads(Path(d.value.path()).read_text(encoding="utf-8"))
            check(payload.get("request_id") == rid, f"{tag} JSON с тем же номером")
            check(
                "стук слышен на холодную" in payload.get("summary", ""),
                f"{tag} замечание в сводке заявки",
            )
            api = page.request.get(f"{BASE}/api/defect-requests/{rid}")
            check(
                api.status == 200 and api.json()["payload"] == payload,
                f"{tag} заявка по API совпадает с JSON ({api.status})",
            )
            page.screenshot(path=f"{OUT}/{tag}-stand-confirmed.png", full_page=True)
        sw = page.evaluate("document.documentElement.scrollWidth")
        check(sw <= width, f"{tag} нет горизонтальной прокрутки ({sw})")
        page.close()
    browser.close()
print("ERRORS:", errors)
sys.exit(1 if errors else 0)
