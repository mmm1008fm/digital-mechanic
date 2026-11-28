"""Функции стенда, которые трудно проверить руками: пять двигателей из руководств, диктовка,
офлайн и ошибки сервера, печатный лист, восстановление после перезагрузки. Без LLM.

Запуск: python tests/browser/resilience_e2e.py http://127.0.0.1:8000
"""
import json
import re
import sys
import time

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
failures = 0

# Модель двигателя из руководств заказчика → ожидаемый тип схемы (подпись) и узлы, которых быть не должно.
MODELS = {
    "ЯМЗ-236М2": ("V-образный шестицилиндровый дизель", "свеч"),
    "ЯМЗ-536": ("рядный шестицилиндровый дизель", "свеч"),
    "ЗМЗ-5234.10": ("V-образный восьмицилиндровый бензиновый", "форсунк"),
    "ЗМЗ-40904.10": ("рядный четырёхцилиндровый бензиновый", "форсунк"),
    "ЗМЗ-40905.10": ("рядный четырёхцилиндровый бензиновый", "форсунк"),
}

FAKE_VOICE = """
window.__voiceMode = 'ok';
class FakeRecognition {
  start() {
    setTimeout(() => {
      if (window.__voiceMode === 'denied') { this.onerror && this.onerror({ error: 'not-allowed' }); return; }
      const alt = { transcript: ' какой зазор впускного клапана ' };
      const result = Object.assign([alt], { isFinal: true });
      this.onresult && this.onresult({ results: [result] });
      this.onend && this.onend();
    }, 50);
  }
  abort() {}
}
window.SpeechRecognition = FakeRecognition;
window.__printed = 0;
window.print = () => { window.__printed += 1; };
"""


def check(name, ok, detail=""):
    global failures
    print(("OK   " if ok else "FAIL ") + name + (f" ({detail})" if detail and not ok else ""))
    failures += 0 if ok else 1


def swap_model(model):
    def handler(route, request):
        response = route.fetch()
        try:
            data = response.json()
        except Exception:
            route.fulfill(response=response)
            return

        def fix(x):
            if isinstance(x, dict):
                return {k: fix(v) for k, v in x.items()}
            if isinstance(x, list):
                return [fix(v) for v in x]
            return model if isinstance(x, str) and re.fullmatch(r"УЧ-ДВС-[АБ]", x) else x

        route.fulfill(response=response, json=fix(data))
    return handler


with sync_playwright() as p:
    browser = p.chromium.launch()

    # 1. Пять двигателей из руководств: тип схемы, подпись, красные точки только на узлах своего топлива.
    for model, (label, foreign) in MODELS.items():
        for w, h in ((390, 844), (1440, 900)):
            page = browser.new_page(viewport={"width": w, "height": h})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route(re.compile(r".*/api/vehicles.*"), swap_model(model))
            page.goto(BASE + "/#/nodes")
            page.wait_for_function("/\d,\d\d/.test(document.getElementById('nodes-value').textContent)", timeout=20000)
            time.sleep(0.8)
            note = page.inner_text("#nodes-note")
            check(f"{model} {w}: подпись типа «{label}»", label in note, note[:120])
            check(f"{model} {w}: подпись про нейросеть", "нейросет" in note)
            img = page.locator("#scr-nodes .engine-wrap img")
            check(f"{model} {w}: картинка схемы загрузилась",
                  img.count() == 1 and img.evaluate("i => i.complete && i.naturalWidth > 0"))
            names = [b.get_attribute("aria-label") or "" for b in page.locator("#scr-nodes .engine-dot").all()]
            check(f"{model} {w}: нет точек на чужих узлах", not any(foreign in n.lower() for n in names), str(names))
            box = page.locator("#scr-nodes .engine-wrap").bounding_box()
            inside = all(
                box["x"] - 1 <= d["x"] + d["width"] / 2 <= box["x"] + box["width"] + 1
                and box["y"] - 1 <= d["y"] + d["height"] / 2 <= box["y"] + box["height"] + 1
                for d in (b.bounding_box() for b in page.locator("#scr-nodes .engine-dot").all()))
            check(f"{model} {w}: точки внутри схемы", inside)
            check(f"{model} {w}: без ошибок JS", not errors, "; ".join(errors[:2]))
            page.close()

    # 2. Диктовка: распознанный текст попадает в поле и уходит вопросом; отказ микрофона объясняется.
    page = browser.new_page(viewport={"width": 390, "height": 844})
    page.add_init_script(FAKE_VOICE)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE + "/?voice=1#/chat")
    page.wait_for_selector("#voice-button:not([disabled])", timeout=15000)
    page.click("#voice-button")
    page.wait_for_selector(".answer-question", timeout=15000)
    check("диктовка: вопрос ушёл из распознанного текста",
          "зазор впускного клапана" in page.inner_text(".answer-question").lower())
    page.evaluate("window.__voiceMode = 'denied'")
    page.click("#voice-button")
    page.wait_for_function("document.getElementById('voice-status').textContent.includes('микрофон')", timeout=5000)
    check("диктовка: отказ микрофона объяснён", "микрофон" in page.inner_text("#voice-status"))
    check("диктовка: кнопка не залипла", page.get_attribute("#voice-button", "aria-pressed") == "false")
    check("диктовка: без ошибок JS", not errors, "; ".join(errors[:2]))
    page.close()

    # 3. Офлайн: вопрос без сети даёт понятное сообщение, экран не пустеет, после сети работает.
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE + "/#/chat")
    page.wait_for_selector("#question:not([disabled])", timeout=15000)
    ctx.set_offline(True)
    page.fill("#question", "Какой зазор впускного клапана?")
    page.click("#ask-form button[type=submit], #ask-form button >> nth=0")
    time.sleep(2)
    text = page.inner_text("#scr-ask, #ask-panel") if page.locator("#ask-panel").count() else page.inner_text("body")
    check("офлайн: сообщение об ошибке сети", re.search(r"сет|связ|сервер|недоступ|повтор", text.lower()) is not None, text[-200:])
    check("офлайн: экран не пустой", len(page.inner_text("body").strip()) > 200)
    ctx.set_offline(False)
    page.fill("#question", "Какой зазор впускного клапана?")
    page.click("#ask-form button >> nth=0")
    page.wait_for_function("[...document.querySelectorAll('.answer')].some(a => a.innerText.includes('0,25–0,30'))", timeout=15000)
    check("офлайн: после возврата сети ответ приходит", True)
    check("офлайн: без необработанных ошибок JS", not errors, "; ".join(errors[:2]))
    ctx.close()

    # 4. Сервер отвечает 500 на загрузку машин: понятное сообщение, а не пустой экран.
    page = browser.new_page(viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route(re.compile(r".*/api/vehicles$"), lambda route, request: route.fulfill(
        status=500, content_type="application/json",
        body=json.dumps({"error": {"code": "internal", "message": "Сбой сервера", "retryable": True}})))
    page.goto(BASE + "/#/")
    time.sleep(3)
    body = page.inner_text("body")
    check("ошибка 500: экран не пустой", len(body.strip()) > 80)
    check("ошибка 500: сказано, что не так", re.search(r"сбой|ошибк|не удалось|недоступ|повтор", body.lower()) is not None, body[:200])
    check("ошибка 500: заголовок говорит, что машины не загрузились", "не загрузил" in page.inner_text("#vehicle-value"))
    check("ошибка 500: на главном есть кнопка повтора", page.locator("#home-error >> text=Повторить загрузку").is_visible())
    page.unroute(re.compile(r".*/api/vehicles$"))
    page.locator("#home-error >> text=Повторить загрузку").click()
    page.wait_for_function("!document.getElementById('home-error')", timeout=15000)
    check("ошибка 500: после повтора машина загружена", "машина" in page.inner_text("#vehicle-value").lower())
    check("ошибка 500: без необработанных ошибок JS", not errors, "; ".join(errors[:2]))
    page.close()

    # 5. Печатный лист и восстановление заявки после перезагрузки.
    page = browser.new_page(viewport={"width": 1440, "height": 900})
    page.add_init_script(FAKE_VOICE)
    page.goto(BASE + "/#/order")
    page.get_by_role("button", name="Подготовить заявку").click()
    page.get_by_role("button", name="Подтвердить и отправить").click()
    page.wait_for_selector(".request-id", timeout=15000)
    rid = page.inner_text(".request-id")
    page.click("#print-sheet")
    time.sleep(0.5)
    sheet = page.inner_text("#sheet") if page.locator("#sheet").count() else ""
    check("печать: вызвана печать браузера", page.evaluate("window.__printed") == 1)
    check("печать: в листе машина и проверки", "ДВС" in sheet and len(sheet) > 100, sheet[:120])
    page.reload()
    page.goto(BASE + "/#/order")
    page.wait_for_selector(".request-id", timeout=15000)
    check("перезагрузка: подтверждённая заявка восстановлена", page.inner_text(".request-id") == rid)
    page.close()
    browser.close()

print("ИТОГ:", "ошибок нет" if not failures else f"ошибок {failures}")
sys.exit(1 if failures else 0)
