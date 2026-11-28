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


def smooth_scroll(page, locator, block: str = "center") -> None:
    locator.evaluate(f"(el) => el.scrollIntoView({{ behavior: 'smooth', block: '{block}' }})")
    page.wait_for_timeout(500)


def spin_3d(page) -> None:
    stage = page.locator("#p3d canvas").first
    if not stage.is_visible():
        return
    box = stage.bounding_box()
    if not box:
        return
    cx = box["x"] + box["width"] * 0.5
    cy = box["y"] + box["height"] * 0.5
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx + 120, cy - 12, steps=28)
    page.mouse.up()
    page.wait_for_timeout(350)


def go(page, route: str) -> None:
    page.evaluate(f"location.hash = '{route}'")
    page.wait_for_timeout(650)


def pick(page, vehicle_id: str, session_id: str) -> None:
    page.select_option("#vehicle", vehicle_id)
    page.wait_for_timeout(450)
    page.select_option("#session", session_id)
    page.wait_for_function("document.querySelector('#answers .bubble-bot, #result-body .claim, #result-body .empty, #uni-status')?.textContent?.trim()?.length > 0")
    page.wait_for_timeout(1000)


def ask(page, text: str) -> None:
    before = page.locator("#answers .answer").count()
    box = page.locator("#question")
    box.click()
    box.fill("")
    box.type(text, delay=22)
    page.wait_for_timeout(300)
    page.click("#ask-form button[type=submit]")
    page.wait_for_function(f"document.querySelectorAll('#answers .answer').length > {before}", timeout=60000)
    smooth_scroll(page, page.locator("#answers .answer").last, block="end")
    page.wait_for_timeout(int(1800 * _PACE_SCALE))


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Запись деморолика на данных заказчика одним дублем")
    parser.add_argument("base_url", nargs="?", default="http://127.0.0.1:8829")
    parser.add_argument("out_dir", nargs="?", default="demo-customer-video")
    parser.add_argument("--hero-vehicle", default="A427MA78")
    parser.add_argument("--hero-session", default="S-0032")
    parser.add_argument("--measure-question", default="Температура охлаждающей жидкости 105 °C, это нормально?")
    parser.add_argument("--order-comment", default="Осмотр узла на посту, проверка креплений и допусков по руководству")
    parser.add_argument("--width", type=int, default=1600)
    parser.add_argument("--height", type=int, default=900)
    parser.add_argument("--headed", action="store_true", help="Открыть видимое окно браузера (под живую запись с голосом)")
    parser.add_argument("--no-captions", action="store_true", help="Скрыть нижние субтитры (чистый экран под озвучку)")
    parser.add_argument("--pace-scale", type=float, default=1.0, help="Множитель длительности пауз (например, 1.25–1.35 под озвучку)")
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
            viewport={"width": args.width, "height": args.height},
            record_video_dir=str(out),
            record_video_size={"width": args.width, "height": args.height},
            color_scheme="light",
            ignore_https_errors=True,
        )
        page = context.new_page()

        # ТК-01: Сводка парка главного механика (50 ТС) и переход к приоритетной машине
        page.goto(f"{base}/fleet.html")
        page.wait_for_selector(".quality-row", timeout=30000)
        page.wait_for_timeout(400)
        if args.headed:
            print("[READY] Старт через 3 с — можно нажимать Запись...", flush=True)
            page.wait_for_timeout(3000)
        say(page, f"ТК-01 · Главный механик: 50 ТС, 18 в карантине. Открываем {args.hero_vehicle} (ЯМЗ-236М2).", 3400)

        hero_link = page.locator(f"a[href*='vehicle={args.hero_vehicle}']").first
        smooth_scroll(page, hero_link)
        page.wait_for_timeout(400)
        hero_link.click()
        page.wait_for_selector("#session:not([disabled])", timeout=30000)
        if page.locator("#session").input_value() != args.hero_session:
            page.select_option("#session", args.hero_session)
        page.wait_for_function("document.body.dataset.tone === 'warn'", timeout=20000)

        # ТК-02: Кнопка запроса диагностики, 3D/схема, заключение со страницей PDF
        if page.locator("#uni-get").is_visible():
            page.click("#uni-get")
            page.wait_for_timeout(900)
        try:
            page.locator("#p3d canvas").first.wait_for(state="visible", timeout=12000)
            page.wait_for_timeout(400)
            spin_3d(page)
        except Exception:
            pass
        say(page, "ТК-02 · Вердикт вместо JSON и 3D/схема двигателя: отмечены проблемные узлы.", 2200)

        if page.locator("#p3d-flat").is_visible():
            page.click("#p3d-flat")
            page.wait_for_timeout(700)
            dots = page.locator("#hero .engine-dot")
            if dots.count() > 0:
                dots.first.click()
                page.wait_for_selector("#part-dialog[open]", timeout=10000)
                say(page, "Карточка узла: вероятные причины и первоочередная проверка.", 3000)
                page.keyboard.press("Escape")
                page.wait_for_timeout(450)
            if page.locator("#p3d-3d").is_visible():
                page.click("#p3d-3d")
                try:
                    page.locator("#p3d canvas").first.wait_for(state="visible", timeout=10000)
                except Exception:
                    if page.locator("#p3d-flat").is_visible():
                        page.click("#p3d-flat")

        go(page, "#/result")
        page.wait_for_selector("#scr-result .citation", timeout=15000)
        page.evaluate("window.scrollTo({ top: 0, behavior: 'smooth' })")
        say(page, "Графики оценки, причины и дословные выдержки с указанием страницы PDF.", 3000)
        page.locator("#scr-result .page-toggle").first.click()
        page.locator("#scr-result .page-view").first.wait_for(timeout=15000)
        smooth_scroll(page, page.locator("#scr-result .page-view").first)
        say(page, "Каждое утверждение подтверждено страницей руководства ЯМЗ-236 с подсветкой.", 3600)

        # ТК-03: График динамики anomaly_score
        go(page, "#/history")
        page.wait_for_selector("#hist-list li", timeout=15000)
        page.evaluate("window.scrollTo({ top: 0, behavior: 'smooth' })")
        say(page, "ТК-03 · График динамики (B2): рост оценки отклонения выше порога нормы 0,50.", 3800)

        # ТК-04..06: Чат с Claude Sonnet 5.5
        go(page, "#/")
        page.wait_for_selector("#question:not([disabled])", timeout=15000)
        say(page, "ТК-04..06 · Чат с агентом (Claude Sonnet 5.5): выбор инструментов и проверка цитат.", 2000)
        ask(page, "Можно ли своим ходом перегнать машину на базу?")
        say(page, "С2 · Перегон: агент сверил историю и руководство, не домысливает при отсутствии нормы.", 3200)

        ask(page, args.measure_question)
        say(page, "Сверка замера с допуском реального руководства со ссылкой на страницы PDF.", 3400)

        ask(page, "Какой зазор клапанов у ЯМЗ 238?")
        say(page, "Чужая модель (ЯМЗ-238): немедленный отказ без подстановки норм другого двигателя.", 3200)

        # ТК-07: Заявка в ТОиР (предпросмотр → правка → подтверждение)
        go(page, "#/order")
        page.get_by_role("button", name="Подготовить заявку").click()
        page.wait_for_selector("text=Черновик заявки, версия 1", timeout=15000)
        page.wait_for_timeout(1200)
        comment_box = page.locator("#preview-comment")
        comment_box.click()
        comment_box.fill("")
        comment_box.type(args.order_comment, delay=22)
        page.wait_for_timeout(300)
        page.click("text=Сохранить изменения")
        page.wait_for_selector("text=Черновик заявки, версия 2", timeout=15000)
        smooth_scroll(page, page.locator("#confirm-button"), block="end")
        say(page, "ТК-07 · Черновик заявки (v2): работы со ссылками и запчасти. Отправок в ТОиР ещё 0.", 3000)
        page.click("#confirm-button")
        page.wait_for_selector(".request-id", timeout=20000)
        smooth_scroll(page, page.locator(".request-id").first)
        say(page, "После явного подтверждения заявка ушла в Mock ТОиР (TKT-), повтор не создаёт дубль.", 3600)

        # ТК-08..09: Сбой записи и норма
        go(page, "#/")
        pick(page, "P456AT178", "S-0003")
        say(page, "ТК-08 · Сбой записи (check_failed): диагноз и заявка заблокированы.", 3400)
        pick(page, "P456AT178", "S-0001")
        say(page, "ТК-09 · Норма: зелёный статус, эксплуатация разрешена.", 3000)

        # ТК-10: Несовместимый код ML с конструкцией ДВС
        pick(page, "Y652CK98", "S-0132")
        go(page, "#/result")
        page.wait_for_selector("text=расходится с конструкцией", timeout=15000)
        smooth_scroll(page, page.locator("text=расходится с конструкцией").first)
        say(page, "ТК-10 · Код F08 (дизель) на бензиновом ЗМЗ-5234.10: явный отказ и блок ТОиР.", 3800)

        video = page.video
        context.close()
        browser.close()
        print("VIDEO", video.path())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
