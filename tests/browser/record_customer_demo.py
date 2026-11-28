"""Запись контрольного демовидео по ПМИ на реальных данных задачи (одним фрагментом без склеек).

Запуск против живого стенда или локального сервера с данными заказчика:
    uv run --with playwright python tests/browser/record_customer_demo.py http://127.0.0.1:8829 /tmp/customer-demo

Скрипт проходит ТК-01…ТК-10 по docs/demo-pmi.md в одном окне браузера и сохраняет WebM (< 3 минут).
При наличии параметра --hero-vehicle и --hero-session можно использовать резервный сеанс (например Y439TH198 S-0070).
"""

import argparse
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

CAPTION = """
(text) => {
  let box = document.getElementById('demo-caption');
  if (!box) {
    box = document.createElement('div');
    box.id = 'demo-caption';
    box.style.cssText = 'position:fixed;left:50%;bottom:14px;transform:translateX(-50%);width:max-content;max-width:920px;'
      + 'background:rgba(17,17,17,0.92);color:#fff;font:600 16px/1.35 Arial,sans-serif;padding:8px 14px;'
      + 'border-radius:10px;z-index:2147483647;text-align:center;pointer-events:none;box-shadow:0 6px 20px rgba(0,0,0,0.28)';
    document.body.append(box);
  }
  const dialog = document.querySelector('dialog[open]');
  (dialog || document.body).append(box);
  box.textContent = text;
}
"""

_CAPTION_ON = True
_PACE_SCALE = 1.0


def say(page, text: str, pause: int = 2400) -> None:
    print(f"[CUE] {text}", flush=True)
    if _CAPTION_ON:
        page.evaluate(CAPTION, text)
    page.wait_for_timeout(int(pause * _PACE_SCALE))


def go(page, route: str) -> None:
    page.evaluate(f"location.hash = '{route}'")
    page.wait_for_timeout(600)


def pick(page, vehicle_id: str, session_id: str) -> None:
    page.select_option("#vehicle", vehicle_id)
    page.wait_for_timeout(400)
    page.select_option("#session", session_id)
    page.wait_for_function("document.querySelector('#answers .bubble-bot, #result-body .claim, #result-body .empty, #uni-status')?.textContent?.trim()?.length > 0")
    page.wait_for_timeout(900)


def ask(page, text: str) -> None:
    before = page.locator("#answers .answer").count()
    box = page.locator("#question")
    box.fill(text)
    page.wait_for_timeout(250)
    page.click("#ask-form button[type=submit]")
    page.wait_for_function(f"document.querySelectorAll('#answers .answer').length > {before}", timeout=60000)
    page.locator("#answers .answer").last.scroll_into_view_if_needed()
    page.wait_for_timeout(int(1600 * _PACE_SCALE))


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Запись деморолика на данных заказчика одним дублем")
    parser.add_argument("base_url", nargs="?", default="http://127.0.0.1:8829")
    parser.add_argument("out_dir", nargs="?", default="demo-customer-video")
    parser.add_argument("--hero-vehicle", default="A427MA78")
    parser.add_argument("--hero-session", default="S-0032")
    parser.add_argument("--measure-question", default="Температура охлаждающей жидкости 105 °C, это нормально?")
    parser.add_argument("--headed", action="store_true", help="Открыть видимое окно браузера (под живую запись с голосом)")
    parser.add_argument("--no-captions", action="store_true", help="Скрыть нижние субтитры (для записи с озвучкой)")
    parser.add_argument("--pace-scale", type=float, default=1.0, help="Множитель длительности пауз (например, 1.35 под спокойную речь)")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    global _CAPTION_ON, _PACE_SCALE
    args = parse_args(argv)
    _CAPTION_ON = not args.no_captions
    _PACE_SCALE = max(0.5, float(args.pace_scale))
    base = args.base_url.rstrip("/")
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.headed)
        context = browser.new_context(
            viewport={"width": 1280, "height": 720},
            record_video_dir=str(out),
            record_video_size={"width": 1280, "height": 720},
            color_scheme="light",
            ignore_https_errors=True,
        )
        page = context.new_page()

        # ТК-01: Сводка парка главного механика (50 ТС) и переход к приоритетной машине
        page.goto(f"{base}/fleet.html")
        page.wait_for_selector(".quality-row", timeout=30000)
        if args.headed:
            print("[READY] Старт через 3 с — можно нажимать Запись...", flush=True)
            page.wait_for_timeout(3000)
        say(page, f"ТК-01 · Главный механик: 50 ТС, 18 в карантине. Открываем {args.hero_vehicle} (ЯМЗ-236М2).", 3200)

        page.locator(f"a[href*='vehicle={args.hero_vehicle}']").first.click()
        page.wait_for_selector("#session:not([disabled])", timeout=30000)
        if page.locator("#session").input_value() != args.hero_session:
            page.select_option("#session", args.hero_session)
        page.wait_for_function("document.body.dataset.tone === 'warn'", timeout=20000)

        # ТК-02: Кнопка запроса диагностики, 3D/схема, заключение со страницей PDF
        if page.locator("#uni-get").is_visible():
            page.click("#uni-get")
            page.wait_for_timeout(1200)
        say(page, "ТК-02 · Вердикт вместо JSON и 3D/схема двигателя: отмечены проблемные узлы.", 2800)

        if page.locator("#p3d-flat").is_visible():
            page.click("#p3d-flat")
            page.wait_for_selector("#hero .engine-dot", timeout=10000)
            page.locator("#hero .engine-dot").first.click()
            page.wait_for_selector("#part-dialog[open]", timeout=10000)
            say(page, "Карточка узла: вероятные причины и первоочередная проверка.", 2600)
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
            if page.locator("#p3d-3d").is_visible():
                page.click("#p3d-3d")

        go(page, "#/result")
        page.wait_for_selector("#scr-result .citation", timeout=15000)
        if page.locator("#charts").is_visible():
            say(page, "Графики результата диагностики: реальные оценки и порог без выдуманных процентов.", 2600)
        page.locator("#scr-result .page-toggle").first.click()
        page.locator("#scr-result .page-view").first.wait_for(timeout=15000)
        page.locator("#scr-result .page-view").first.scroll_into_view_if_needed()
        say(page, "Каждое утверждение подтверждено страницей руководства ЯМЗ-236 с подсветкой.", 3400)

        # ТК-03: График динамики anomaly_score
        go(page, "#/history")
        page.wait_for_selector("#hist-list li", timeout=15000)
        say(page, "ТК-03 · График динамики (B2): рост оценки отклонения выше порога нормы 0,50.", 3200)

        # ТК-04..06: Чат с Claude Sonnet 5.5
        go(page, "#/")
        page.wait_for_selector("#question:not([disabled])", timeout=15000)
        say(page, "ТК-04..06 · Чат с агентом (Claude Sonnet 5.5): выбор инструментов и проверка цитат.", 2000)
        ask(page, "Можно ли своим ходом перегнать машину на базу?")
        say(page, "С2 · Перегон: агент сверил историю и руководство, не домысливает при отсутствии нормы.", 2600)

        ask(page, args.measure_question)
        say(page, "Сверка замера с допуском реального руководства со ссылкой на страницы PDF.", 2600)

        ask(page, "Какой зазор клапанов у ЯМЗ 238?")
        say(page, "Чужая модель (ЯМЗ-238): немедленный отказ без подстановки норм другого двигателя.", 2600)

        # ТК-07: Заявка в ТОиР (предпросмотр → правка → подтверждение)
        go(page, "#/order")
        page.get_by_role("button", name="Подготовить заявку").click()
        page.wait_for_selector("text=Черновик заявки, версия 1", timeout=15000)
        page.locator("#preview-comment").fill("Требуется осмотр узла на холодную и проверка по руководству")
        page.click("text=Сохранить изменения")
        page.wait_for_selector("text=Черновик заявки, версия 2", timeout=15000)
        say(page, "ТК-07 · Черновик заявки (v2): работы со ссылками и запчасти. Отправок в ТОиР ещё 0.", 2600)
        page.click("#confirm-button")
        page.wait_for_selector(".request-id", timeout=20000)
        page.locator(".request-id").first.scroll_into_view_if_needed()
        say(page, "После явного подтверждения заявка ушла в Mock ТОиР (TKT-), повтор не создаёт дубль.", 3000)

        # ТК-08..09: Сбой записи и норма
        go(page, "#/")
        pick(page, "P456AT178", "S-0003")
        say(page, "ТК-08 · Сбой записи (check_failed): диагноз и заявка заблокированы.", 2800)
        pick(page, "P456AT178", "S-0001")
        say(page, "ТК-09 · Норма: зелёный статус, эксплуатация разрешена.", 2400)

        # ТК-10: Несовместимый код ML с конструкцией ДВС
        pick(page, "Y652CK98", "S-0132")
        go(page, "#/result")
        page.wait_for_selector("text=расходится с конструкцией", timeout=15000)
        page.locator("text=расходится с конструкцией").first.scroll_into_view_if_needed()
        say(page, "ТК-10 · Код F08 (дизель) на бензиновом ЗМЗ-5234.10: явный отказ и блок ТОиР.", 3400)

        video = page.video
        context.close()
        browser.close()
        print("VIDEO", video.path())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
