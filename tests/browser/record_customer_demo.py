"""Запись контрольного демовидео по ПМИ на реальных данных задачи (одним фрагментом без склеек).

Запуск против живого стенда или локального сервера с данными заказчика:
    uv run --with playwright python tests/browser/record_customer_demo.py https://194-87-25-215.sslip.io:2099 /tmp/customer-demo

Скрипт проходит ТК-01…ТК-10 по docs/demo-pmi.md с видимым курсором, плавным ведением мыши и подсветкой кликов.
"""

import argparse
import math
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

VISIBLE_CURSOR_INIT = """
(() => {
  const CURSOR_ID = '__demo-cursor';
  const STYLE_ID = '__demo-cursor-style';
  let curX = 800, curY = 450;

  function ensureStyle() {
    if (document.getElementById(STYLE_ID)) return;
    const st = document.createElement('style');
    st.id = STYLE_ID;
    st.textContent = `
      html { scroll-behavior: smooth; }
      #${CURSOR_ID} {
        position: fixed; left: 0; top: 0; width: 28px; height: 28px;
        transform: translate3d(${curX - 4}px, ${curY - 3}px, 0);
        pointer-events: none; z-index: 2147483647;
        filter: drop-shadow(0 2px 5px rgba(0,0,0,0.42));
        transition: transform 16ms linear;
      }
      .__demo-ripple {
        position: fixed; width: 20px; height: 20px; border-radius: 50%;
        border: 3px solid #1f4e79; background: rgba(31,78,121,0.22);
        pointer-events: none; z-index: 2147483646;
        transform: translate(-50%, -50%) scale(0.5); opacity: 1;
        animation: __demo-ripple-anim 520ms ease-out forwards;
      }
      @keyframes __demo-ripple-anim {
        to { transform: translate(-50%, -50%) scale(2.4); opacity: 0; }
      }
    `;
    (document.head || document.documentElement).appendChild(st);
  }

  function hostEl() {
    return document.querySelector('dialog[open]') || document.documentElement;
  }

  function ensureCursor() {
    ensureStyle();
    let el = document.getElementById(CURSOR_ID);
    if (!el) {
      el = document.createElement('div');
      el.id = CURSOR_ID;
      el.innerHTML = '<svg width="28" height="28" viewBox="0 0 28 28" xmlns="http://www.w3.org/2000/svg">'
        + '<path d="M4 3 L4 23 L9.8 17.6 L14.1 25 L17.1 23.4 L12.9 16 L21 15.8 Z" '
        + 'fill="#111111" stroke="#ffffff" stroke-width="2.1" stroke-linejoin="round"/></svg>';
    }
    const host = hostEl();
    if (el.parentNode !== host) host.appendChild(el);
    return el;
  }

  function moveAt(x, y) {
    curX = x; curY = y;
    const el = ensureCursor();
    el.style.transform = `translate3d(${x - 4}px, ${y - 3}px, 0)`;
  }

  function rippleAt(x, y) {
    ensureCursor();
    const r = document.createElement('div');
    r.className = '__demo-ripple';
    r.style.left = `${x}px`;
    r.style.top = `${y}px`;
    hostEl().appendChild(r);
    setTimeout(() => r.remove(), 550);
  }

  window.addEventListener('mousemove', (e) => moveAt(e.clientX, e.clientY), true);
  window.addEventListener('mousedown', (e) => { moveAt(e.clientX, e.clientY); rippleAt(e.clientX, e.clientY); }, true);
  document.addEventListener('DOMContentLoaded', () => ensureCursor(), { once: true });
})();
"""

_CAPTION_ON = True
_PACE_SCALE = 1.0
_POS = [800.0, 450.0]


def say(page, text: str, pause: int = 2400) -> None:
    print(f"[CUE] {text}", flush=True)
    if _CAPTION_ON:
        page.evaluate(CAPTION, text)
    page.wait_for_timeout(int(pause * _PACE_SCALE))


def move_mouse(page, tx: float, ty: float, steps: int = 28) -> None:
    sx, sy = _POS[0], _POS[1]
    dist = math.hypot(tx - sx, ty - sy)
    n = max(12, min(40, int(steps * max(0.5, min(1.5, dist / 350.0)))))
    for i in range(1, n + 1):
        # Плавная кривая ease-in-out для естественного движения курсора.
        t = i / n
        ease = t * t * (3.0 - 2.0 * t)
        nx = sx + (tx - sx) * ease
        ny = sy + (ty - sy) * ease
        page.mouse.move(nx, ny)
        page.wait_for_timeout(16)
    _POS[0], _POS[1] = tx, ty


def smooth_scroll(page, locator, block: str = "center") -> None:
    locator.evaluate(f"(el) => el.scrollIntoView({{ behavior: 'smooth', block: '{block}' }})")
    prev_y = None
    for _ in range(18):
        page.wait_for_timeout(110)
        box = locator.bounding_box()
        cur_y = box["y"] if box else None
        if cur_y is not None and prev_y is not None and abs(cur_y - prev_y) < 1.5:
            break
        prev_y = cur_y


def click_el(page, locator, hover_ms: int = 340, after_ms: int = 550) -> None:
    locator.wait_for(state="visible", timeout=15000)
    smooth_scroll(page, locator)
    box = locator.bounding_box()
    if not box:
        locator.click()
        return
    tx = box["x"] + box["width"] * 0.5
    ty = box["y"] + box["height"] * 0.5
    move_mouse(page, tx, ty)
    # Если верстка докрутилась за время движения, подводим точно в центр цели.
    box2 = locator.bounding_box()
    if box2:
        tx = box2["x"] + box2["width"] * 0.5
        ty = box2["y"] + box2["height"] * 0.5
        page.mouse.move(tx, ty)
        _POS[0], _POS[1] = tx, ty
    page.wait_for_timeout(int(hover_ms * min(1.3, _PACE_SCALE)))
    page.mouse.down()
    page.wait_for_timeout(110)
    page.mouse.up()
    page.wait_for_timeout(int(after_ms * min(1.3, _PACE_SCALE)))


def spin_3d(page) -> None:
    stage = page.locator("#p3d canvas").first
    if not stage.is_visible():
        return
    box = stage.bounding_box()
    if not box:
        return
    cx = box["x"] + box["width"] * 0.45
    cy = box["y"] + box["height"] * 0.52
    move_mouse(page, cx, cy)
    page.wait_for_timeout(250)
    page.mouse.down()
    move_mouse(page, cx + 135, cy - 14, steps=34)
    page.mouse.up()
    page.wait_for_timeout(450)


def go_link(page, selector: str, fallback_hash: str) -> None:
    loc = page.locator(selector).first
    if loc.count() > 0 and loc.is_visible():
        click_el(page, loc, hover_ms=320, after_ms=650)
    else:
        page.evaluate(f"location.hash = '{fallback_hash}'")
        page.wait_for_timeout(700)


def pick(page, vehicle_id: str, session_id: str) -> None:
    veh = page.locator("#vehicle")
    smooth_scroll(page, veh, block="nearest")
    box = veh.bounding_box()
    if box:
        move_mouse(page, box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
        page.mouse.down()
        page.wait_for_timeout(80)
        page.mouse.up()
    page.select_option("#vehicle", vehicle_id)
    page.wait_for_timeout(600)

    ses = page.locator("#session")
    sbox = ses.bounding_box()
    if sbox:
        move_mouse(page, sbox["x"] + sbox["width"] * 0.5, sbox["y"] + sbox["height"] * 0.5)
        page.mouse.down()
        page.wait_for_timeout(80)
        page.mouse.up()
    page.select_option("#session", session_id)
    page.wait_for_function("document.querySelector('#answers .bubble-bot, #result-body .claim, #result-body .empty, #uni-status')?.textContent?.trim()?.length > 0")
    page.wait_for_timeout(int(1200 * _PACE_SCALE))


def ask(page, text: str) -> None:
    before = page.locator("#answers .answer").count()
    box = page.locator("#question")
    click_el(page, box, hover_ms=260, after_ms=200)
    box.fill("")
    box.type(text, delay=34)
    page.wait_for_timeout(380)
    click_el(page, page.locator("#ask-form button[type=submit]"), hover_ms=280, after_ms=400)
    page.wait_for_function(f"document.querySelectorAll('#answers .answer').length > {before}", timeout=60000)
    smooth_scroll(page, page.locator("#answers .answer").last, block="end")
    page.wait_for_timeout(int(2200 * _PACE_SCALE))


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
    parser.add_argument("--headed", action="store_true", help="Открыть видимое окно браузера")
    parser.add_argument("--no-captions", action="store_true", help="Скрыть нижние субтитры (чистый экран под озвучку)")
    parser.add_argument("--pace-scale", type=float, default=1.4, help="Множитель длительности пауз")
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
        context.add_init_script(VISIBLE_CURSOR_INIT)
        page = context.new_page()

        # ТК-01: Сводка парка главного механика (50 ТС) и переход к приоритетной машине
        page.goto(f"{base}/fleet.html")
        page.wait_for_selector(".quality-row", timeout=30000)
        page.wait_for_timeout(500)
        move_mouse(page, args.width * 0.38, 220)
        if args.headed:
            print("[READY] Старт через 3 с...", flush=True)
            page.wait_for_timeout(3000)
        say(page, f"ТК-01 · Главный механик: 50 ТС, 18 в карантине. Открываем {args.hero_vehicle}.", 3000)

        hero_link = page.locator(f"li[data-vehicle='{args.hero_vehicle}'] a.primary, a[href*='vehicle={args.hero_vehicle}']").first
        click_el(page, hero_link, hover_ms=420, after_ms=700)
        page.wait_for_selector("#session:not([disabled])", timeout=30000)
        if page.locator("#session").input_value() != args.hero_session:
            page.select_option("#session", args.hero_session)
        page.wait_for_function("document.body.dataset.tone === 'warn'", timeout=20000)

        # ТК-02: Схема по умолчанию с красными точками, карточка узла и переключение в 3D
        if page.locator("#uni-get").is_visible():
            click_el(page, page.locator("#uni-get"), hover_ms=300, after_ms=900)
        say(page, "ТК-02 · Вердикт вместо JSON и схема двигателя: отмечены проблемные узлы.", 2200)

        dots = page.locator("#hero .engine-dot")
        if dots.count() > 0 and dots.first.is_visible():
            click_el(page, dots.first, hover_ms=360, after_ms=500)
            page.wait_for_selector("#part-dialog[open]", timeout=10000)
            say(page, "Карточка узла: вероятные причины и первоочередная проверка.", 2800)
            close_btn = page.locator("#part-dialog[open] button").first
            if close_btn.count() > 0 and close_btn.is_visible():
                click_el(page, close_btn, hover_ms=260, after_ms=450)
            else:
                page.keyboard.press("Escape")
                page.wait_for_timeout(450)

        if page.locator("#p3d-3d").is_visible():
            click_el(page, page.locator("#p3d-3d"), hover_ms=320, after_ms=600)
            try:
                page.locator("#p3d canvas").first.wait_for(state="visible", timeout=12000)
                page.wait_for_timeout(400)
                spin_3d(page)
                say(page, "Объёмная модель двигателя для визуальной ориентировки на посту.", 1800)
            except Exception:
                if page.locator("#p3d-flat").is_visible():
                    click_el(page, page.locator("#p3d-flat"))

        # Заключение + графики #235 + страница PDF с подсветкой
        go_link(page, "#home .uni-rows a[href='#/result']", "#/result")
        page.wait_for_selector("#scr-result .citation", timeout=15000)
        page.evaluate("window.scrollTo({ top: 0, behavior: 'smooth' })")
        say(page, "Графики оценки, причины и дословные выдержки с указанием страницы PDF.", 3000)

        toggle = page.locator("#scr-result .page-toggle").first
        click_el(page, toggle, hover_ms=320, after_ms=700)
        page.locator("#scr-result .page-view").first.wait_for(timeout=15000)
        smooth_scroll(page, page.locator("#scr-result .page-view").first)
        say(page, "Каждое утверждение подтверждено страницей руководства с подсветкой.", 3200)

        # ТК-03: График динамики anomaly_score
        go_link(page, "#home .uni-rows a[href='#/history']", "#/history")
        page.wait_for_selector("#hist-list li", timeout=15000)
        page.evaluate("window.scrollTo({ top: 0, behavior: 'smooth' })")
        say(page, "ТК-03 · График динамики (B2): рост оценки отклонения относительно порога 0,50.", 3200)

        # ТК-04..06: Возврат в чат и диалог с Claude Sonnet 5.5
        go_link(page, "#scr-history .screen-head a[href='#/']", "#/")
        page.wait_for_selector("#question:not([disabled])", timeout=15000)
        say(page, "ТК-04..06 · Чат с агентом (Claude Sonnet 5.5): выбор инструментов и проверка цитат.", 1600)
        ask(page, "Можно ли своим ходом перегнать машину на базу?")
        say(page, "С2 · Перегон: честный отказ или ответ строго по руководству этой модели.", 2600)

        ask(page, args.measure_question)
        say(page, "Сверка замера с допуском реального руководства со ссылкой на страницы PDF.", 2800)

        ask(page, "Какой зазор клапанов у ЯМЗ 238?")
        say(page, "Чужая модель (ЯМЗ-238): немедленный отказ без подстановки норм другого двигателя.", 2600)

        # ТК-07: Заявка в ТОиР (предпросмотр → правка → подтверждение)
        go_link(page, "#uni-action a[href='#/order'], #home a[href='#/order']", "#/order")
        prep = page.get_by_role("button", name="Подготовить заявку")
        click_el(page, prep, hover_ms=320, after_ms=700)
        page.wait_for_selector("text=Черновик заявки, версия 1", timeout=15000)
        page.wait_for_timeout(1200)
        comment_box = page.locator("#preview-comment")
        click_el(page, comment_box, hover_ms=260, after_ms=200)
        comment_box.fill("")
        comment_box.type(args.order_comment, delay=32)
        page.wait_for_timeout(400)
        save_btn = page.get_by_role("button", name="Сохранить изменения")
        click_el(page, save_btn, hover_ms=280, after_ms=700)
        page.wait_for_selector("text=Черновик заявки, версия 2", timeout=15000)
        confirm_btn = page.locator("#confirm-button")
        smooth_scroll(page, confirm_btn, block="end")
        say(page, "ТК-07 · Черновик заявки (v2): работы со ссылками и запчасти. Отправок в ТОиР ещё 0.", 2600)
        click_el(page, confirm_btn, hover_ms=340, after_ms=800)
        page.wait_for_selector(".request-id", timeout=20000)
        smooth_scroll(page, page.locator(".request-id").first)
        say(page, "После явного подтверждения заявка ушла в Mock ТОиР (TKT-), повтор не создаёт дубль.", 3000)

        # ТК-08..09: Сбой записи и норма
        go_link(page, "#scr-order .screen-head a[href='#/']", "#/")
        pick(page, "P456AT178", "S-0003")
        say(page, "ТК-08 · Сбой записи (check_failed): диагноз и заявка заблокированы.", 2800)
        pick(page, "P456AT178", "S-0001")
        say(page, "ТК-09 · Норма: зелёный статус, эксплуатация разрешена.", 2400)

        # ТК-10: Несовместимый код ML с конструкцией ДВС
        pick(page, "Y652CK98", "S-0132")
        go_link(page, "#home .uni-rows a[href='#/result']", "#/result")
        page.wait_for_selector("text=расходится с конструкцией", timeout=15000)
        smooth_scroll(page, page.locator("text=расходится с конструкцией").first)
        say(page, "ТК-10 · Код F08 (дизель) на бензиновом ЗМЗ-5234.10: явный отказ и блок ТОиР.", 3200)

        video = page.video
        context.close()
        browser.close()
        print("VIDEO", video.path())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
