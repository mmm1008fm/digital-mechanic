"""Удобства экрана механика: готовые вопросы, диктовка, печатный лист дефектовки.

Не входит в pytest. Сервер с пустой базой:

    uv run --with playwright python tests/browser/ux_e2e.py http://127.0.0.1:8000 /tmp/shots
"""

import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = sys.argv[2] if len(sys.argv) > 2 else "."
errors: list[str] = []

# Подменная диктовка: браузерное распознавание речи в автопроверке недоступно.
FAKE_SPEECH = """
window.SpeechRecognition = class {
  start() {
    setTimeout(() => this.onresult({ results: [Object.assign([{ transcript: 'какой зазор' }], { isFinal: false })] }), 30);
    setTimeout(() => this.onresult({ results: [Object.assign([{ transcript: 'какой зазор впускного клапана' }], { isFinal: true })] }), 60);
  }
  abort() {}
};
window.__printed = 0;
window.print = () => { window.__printed += 1; };
"""


def check(cond: bool, msg: str) -> None:
    print(("OK  " if cond else "FAIL") + " " + msg)
    if not cond:
        errors.append(msg)


with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, tag in [(1280, "wide"), (375, "narrow")]:
        page = browser.new_page(viewport={"width": width, "height": 900})
        page.add_init_script(FAKE_SPEECH)
        page.on("pageerror", lambda e: errors.append(f"js: {e}"))
        page.goto(BASE + "/?view=all&voice=1")
        page.wait_for_selector("#session:not([disabled])")
        page.select_option("#session", "demo-session-003")
        page.wait_for_selector(".status-retry")
        check(not page.is_visible("#hints"), f"{tag} сбой записи: подсказок нет")
        page.select_option("#session", "demo-session-002")
        page.wait_for_selector(".status-anomaly")
        page.wait_for_selector("#hints .hint-chip")
        chips = page.locator("#hints .hint-chip")
        check(chips.count() >= 3, f"{tag} подсказок {chips.count()}")
        first = chips.first.inner_text()
        chips.first.click()
        page.wait_for_selector("#answers .answer")
        answer = page.locator("#answers .answer").last
        check(answer.locator(".answer-question").inner_text() == first, f"{tag} подсказка ушла вопросом: {first}")
        check(answer.get_attribute("data-disposition") == "answer", f"{tag} подсказка дала ответ")
        check(answer.locator(".page-link").count() >= 1, f"{tag} ответ по подсказке со страницей")

        check(page.is_visible("#voice-button"), f"{tag} кнопка диктовки видна")
        page.click("#voice-button")
        page.wait_for_function("document.querySelectorAll('#answers .answer').length >= 2")
        spoken = page.locator("#answers .answer").last
        check(spoken.locator(".answer-question").inner_text() == "какой зазор впускного клапана", f"{tag} продиктованный вопрос показан текстом")
        check(spoken.get_attribute("data-disposition") == "answer", f"{tag} продиктованный вопрос дал ответ")
        check(page.get_attribute("#voice-button", "aria-pressed") == "false", f"{tag} диктовка выключилась сама")
        page.screenshot(path=f"{OUT}/{tag}-ux-hints.png", full_page=True)

        if tag == "wide":
            page.click("text=Подготовить заявку")
            page.wait_for_selector("text=Черновик заявки, версия 1")
            page.click("#confirm-button")
            page.wait_for_selector("#order-panel >> text=подтверждена")
        else:
            page.wait_for_selector("#order-panel >> text=подтверждена")
        page.click("#print-sheet")
        check(page.evaluate("window.__printed") == 1, f"{tag} печать вызвана")
        page.emulate_media(media="print")
        sheet = page.locator("#sheet")
        check(sheet.is_visible() and not page.is_visible("#ask-panel"), f"{tag} на печати только лист")
        text = sheet.inner_text()
        check("Лист дефектовки" in text and "УЧ-ДВС-А" in text and "стр. 4" in text, f"{tag} в листе двигатель и страницы руководства")
        check("Что обнаружено" in text and "Подпись" in text, f"{tag} в листе место для записи механика")
        page.screenshot(path=f"{OUT}/{tag}-ux-sheet.png", full_page=True)
        page.emulate_media(media="screen")
        sw = page.evaluate("document.documentElement.scrollWidth")
        check(sw <= width, f"{tag} нет горизонтальной прокрутки ({sw})")
        page.close()
    browser.close()
print("ERRORS:", errors)
sys.exit(1 if errors else 0)
