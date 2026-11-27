"""Сквозная проверка экрана механика в браузере (Playwright, Chromium).

Не входит в pytest. Запуск при работающем сервере:

    uv run --with playwright python tests/browser/ui_smoke.py http://127.0.0.1:8000 /tmp/shots
"""
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = sys.argv[2] if len(sys.argv) > 2 else "."
errors = []

def check(cond, msg):
    print(("OK  " if cond else "FAIL") + " " + msg)
    if not cond: errors.append(msg)

with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, tag in [(1280, "wide"), (375, "narrow")]:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.on("pageerror", lambda e: errors.append(f"js: {e}"))
        # Реальный API
        page.goto(BASE + "/?view=all")
        page.wait_for_selector("#session:not([disabled])")
        page.select_option("#session", "demo-session-001")
        page.wait_for_selector(".status-normal")
        check(page.is_visible("#ask-panel") and not page.is_visible("#order-panel"), f"{tag} real normal: вопросы есть, заявки нет")
        check(page.is_visible("text=Рекомендация: продолжайте эксплуатацию"), f"{tag} real normal: рекомендация")
        check(page.is_visible("#demo-note"), f"{tag} real demo: пометка учебных данных")
        page.select_option("#session", "demo-session-003")
        page.wait_for_selector(".status-retry")
        check(not page.is_visible("#ask-panel"), f"{tag} real check_failed: вопросов нет")
        page.click("text=Повторить запись")
        check(page.is_visible("text=Как повторить запись"), f"{tag} real retry: инструкция")
        page.select_option("#session", "demo-session-005")
        page.wait_for_selector(".status-review")
        page.select_option("#session", "demo-session-002")
        page.wait_for_selector(".status-anomaly")
        check(page.is_visible("#order-panel"), f"{tag} real anomaly: панель заявки")
        page.screenshot(path=f"{OUT}/{tag}-real-anomaly.png", full_page=True)
        # Контрактный режим
        page.goto(BASE + "/?demo=contract&view=all")
        page.wait_for_selector("#vehicle:not([disabled])")
        check(page.is_visible("#mode-badge"), f"{tag} contract badge")
        page.select_option("#vehicle", "demo-vehicle-offline")
        page.wait_for_selector(".status-error")
        check(page.is_visible("text=Сетевая ошибка") and page.is_visible("text=Повторить загрузку"), f"{tag} сетевая ошибка с повтором")
        page.select_option("#vehicle", "demo-vehicle-01")
        page.wait_for_selector("#session:not([disabled])")
        page.select_option("#session", "demo-session-006")
        page.wait_for_selector("text=Сервис диагностики недоступен")
        check(page.is_visible("text=Повторить загрузку"), f"{tag} 503 с повтором")
        page.select_option("#session", "demo-session-002")
        page.wait_for_selector(".status-anomaly")
        check(page.locator(".claim").count() == 3, f"{tag} заключение: 3 утверждения")
        href = page.locator(".page-link").first.get_attribute("href")
        check(href.endswith("#page=4"), f"{tag} ссылка на физ. страницу {href}")
        r = page.request.get(BASE + href.split("#")[0])
        check(r.status == 200 and r.headers["content-type"] == "application/pdf", f"{tag} PDF открывается")
        page.fill("#question", "Какой зазор впускного клапана?")
        page.click("#ask-form button")
        page.wait_for_selector("[data-disposition=answer] >> text=0,25–0,30")
        check(page.is_visible("text=печатная стр. 3"), f"{tag} печатная метка отдельно")
        page.fill("#question", "Какой зазор клапанов?")
        page.click("#ask-form button")
        page.wait_for_selector("[data-disposition=clarify]")
        page.fill("#question", "давление впрыска форсунок")
        page.click("#ask-form button")
        page.wait_for_selector("[data-disposition=abstain]")
        check(page.locator("#answers .answer").count() == 3, f"{tag} три ответа")
        page.screenshot(path=f"{OUT}/{tag}-contract-answers.png", full_page=True)
        # Смена сеанса сбрасывает ответы
        page.select_option("#session", "demo-session-001")
        page.wait_for_selector(".status-normal")
        check(page.locator("#answers .answer").count() == 0, f"{tag} смена сеанса очищает ответы")
        page.select_option("#session", "demo-session-002")
        page.wait_for_selector(".status-anomaly")
        page.click("text=Сформировать предпросмотр")
        page.wait_for_selector("text=Предпросмотр, версия 1")
        page.click("text=Отменить")
        check(page.is_visible("text=Сформировать предпросмотр"), f"{tag} отмена без заявки")
        page.click("text=Сформировать предпросмотр")
        page.wait_for_selector("text=Предпросмотр, версия 2")
        page.fill("#preview-comment", "стук слышен на холодную")
        page.select_option("#preview-priority", "routine")
        page.click("text=Обновить предпросмотр")
        page.wait_for_selector("text=Предпросмотр, версия 3")
        check(page.is_visible("text=стук слышен на холодную"), f"{tag} замечание в предпросмотре")
        page.screenshot(path=f"{OUT}/{tag}-contract-preview.png", full_page=True)
        page.click("#confirm-button")
        page.wait_for_selector("text=подтверждена")
        rid = page.locator(".status-normal strong").last.inner_text()
        page.click("text=Повторить подтверждение")
        page.wait_for_selector("text=Повтор подтверждения вернул ту же заявку")
        check(rid == page.locator(".status-normal strong").last.inner_text(), f"{tag} повтор сохраняет ID ({rid})")
        with page.expect_download() as d:
            page.click("text=Скачать JSON")
        payload = json.loads(Path(d.value.path()).read_text(encoding="utf-8"))
        shown = json.loads(page.locator("pre.json").inner_text())
        check(payload == shown and payload["confirmation"]["preview_revision"] == 3 and payload["priority"] == "routine", f"{tag} JSON совпадает с payload")
        page.screenshot(path=f"{OUT}/{tag}-contract-confirmed.png", full_page=True)
        sw = page.evaluate("document.documentElement.scrollWidth")
        check(sw <= width, f"{tag} нет горизонтальной прокрутки ({sw})")
        page.close()
    # Статусы передачи в ТОиР (контракт PR #118)
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.on("pageerror", lambda e: errors.append(f"js: {e}"))
    expectations = {
        "local": ("Сохранена без передачи в ТОиР", None, None),
        "queued": ("Передача в ТОиР не завершена", None, "allowed"),
        "delivered": ("Передана в ТОиР", "TKT-0001", None),
        "failed": ("ТОиР отклонила заявку", None, "allowed"),
        "pending_reconciliation": ("Исход передачи неизвестен", None, "confirm"),
    }
    for status, (title, ticket, retry) in expectations.items():
        page.goto(f"{BASE}/?demo=contract&delivery={status}&view=all")
        page.wait_for_selector("#vehicle:not([disabled])")
        page.select_option("#vehicle", "demo-vehicle-01")
        page.wait_for_selector("#session:not([disabled])")
        page.select_option("#session", "demo-session-002")
        page.click("text=Сформировать предпросмотр")
        page.wait_for_selector("text=Предпросмотр, версия 1")
        page.click("#confirm-button")
        page.wait_for_selector(f"[data-delivery={status}]")
        check(page.is_visible(f"text={title}"), f"delivery {status}: заголовок")
        check((page.locator(".external-id").count() > 0) == bool(ticket), f"delivery {status}: номер ТОиР только при наличии")
        check((page.locator("#redeliver").count() > 0) == (retry == "allowed"), f"delivery {status}: кнопка повтора")
        check((page.locator("#duplicate-risk").count() > 0) == (retry == "confirm"), f"delivery {status}: предупреждение о дубле")
        if status == "failed":
            check(page.is_visible("text=Причина: http 404"), "delivery failed: причина")
        if retry == "allowed":
            page.click("#redeliver")
            page.wait_for_selector("[data-delivery=delivered]")
            check(page.locator(".external-id").inner_text() == "TKT-0002", f"delivery {status}: повтор дал TKT-0002")
        if retry == "confirm":
            check(page.locator("#redeliver-confirm").is_disabled(), "delivery pending: кнопка заблокирована без отметки")
            page.screenshot(path=f"{OUT}/delivery-pending.png", full_page=True)
            page.check("#duplicate-risk")
            page.click("#redeliver-confirm")
            page.wait_for_selector("[data-delivery=delivered]")
            check(page.locator(".external-id").inner_text() == "TKT-0002", "delivery pending: повтор с согласием дал TKT-0002")
    page.close()

    # Восстановление после перезагрузки на настоящем сервере
    page = browser.new_page(viewport={"width": 375, "height": 800})
    page.on("pageerror", lambda e: errors.append(f"js: {e}"))
    page.goto(BASE + "/?view=all")
    page.wait_for_selector("#session:not([disabled])")
    page.select_option("#session", "demo-session-002")
    page.wait_for_selector(".status-anomaly")
    if page.locator("text=Сформировать предпросмотр").count():
        page.click("text=Сформировать предпросмотр")
        page.wait_for_selector("#confirm-button")
        page.reload()
        page.wait_for_selector("#session:not([disabled])")
        page.select_option("#session", "demo-session-002")
        page.wait_for_selector("text=Сформировать предпросмотр")
        page.click("text=Сформировать предпросмотр")
        page.wait_for_selector("#confirm-button")
        check(page.locator("#order-status .status-error").count() == 0, "reload: новый предпросмотр без stale_preview")
        page.click("#confirm-button")
        page.wait_for_selector("[data-delivery]")
    rid = page.locator(".status-normal strong").last.inner_text()
    page.reload()
    page.wait_for_selector("#session:not([disabled])")
    page.select_option("#session", "demo-session-002")
    page.wait_for_selector("[data-delivery]")
    check(page.locator(".status-normal strong").last.inner_text() == rid, f"reload: заявка восстановлена ({rid})")
    check(page.is_visible("text=уже подтверждена"), "reload: пометка о прежнем подтверждении")
    page.screenshot(path=f"{OUT}/reload-restored.png", full_page=True)
    page.close()
    browser.close()
print("ERRORS:", errors)
sys.exit(1 if errors else 0)
