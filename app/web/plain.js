"use strict";
// Вердикт человеческим языком первой репликой чата (единый экран, body.uni).
// Слова причин, проверок и риска берутся из выдержек руководства дословно: убираются только
// номера пунктов, служебные вступления и коды признаков.
(function () {
  const CODE = /\b(?:[A-Z][A-Z0-9]*_[A-Z0-9_]+|[A-Z]\d{2,})\b/g;

  const upperFirst = (text) => (text ? text.charAt(0).toUpperCase() + text.slice(1) : text);
  const lowerFirst = (text) => (text ? text.charAt(0).toLowerCase() + text.slice(1) : text);
  const dot = (text) => (/[.!?…]$/.test(text) ? text : text + ".");

  // «2.2. Текст» → «Текст», коды вида DEMO_… и F01 заменяются словами.
  function clean(text) {
    let out = String(text || "").replace(/\s+/g, " ").trim();
    out = out.replace(/^(?:п\.\s*)?\d+(?:\.\d+)*[.)]\s+/i, "");
    out = out.replace(new RegExp("^При (?:сигнале|коде|признаке|ошибке) " + CODE.source + ",?\\s+", ""), "");
    out = out.replace(new RegExp("(сигнал[а-я]*|код[а-я]*|признак[а-я]*) " + CODE.source, "g"), "этом признаке");
    out = out.replace(CODE, "этом признаке");
    return dot(upperFirst(out.trim()));
  }

  const firstSentence = (text) => {
    const found = /^.*?[.!?…](?=\s|$)/.exec(text);
    return found ? found[0] : text;
  };

  // Выдержка из таблицы руководства обычной фразой. Слова выдержки не меняются: убирается служебная разметка
  // таблицы (номер таблицы, заголовок графы, номер строки), обрезается приклеившаяся соседняя строка таблицы,
  // сплошные прописные переводятся в обычные. Если строка не разобралась, она не показывается вовсе.
  const FIX_VERB = "(?:Заменить|Проверить|Отрегулировать|Зарядить|Устранить|Очистить|Промыть|Подтянуть|Затянуть|Долить|Слить|Снять"
    + "|Установить|Отремонтировать|Притереть|Продуть|Прокачать|Удалить|Восстановить|Обратиться|Выявить|Зачистить|Смазать"
    + "|Натянуть|Довести|Заправить|Прогреть|Отправить|Настроить|Найти|Разобрать|Залить|Сменить|Подключить|Выяснить"
    + "|Отсоединить|Вывернуть|Закрепить|Прочистить|Заменять|Произвести|Провести|Убедиться|Пустить|Остановить|Дать)";
  const sentenceCase = (text) => {
    const letters = text.replace(/[^A-Za-zА-Яа-яЁё]/g, "");
    const upper = letters.replace(/[^A-ZА-ЯЁ]/g, "");
    return letters.length > 6 && upper.length > letters.length * 0.7 ? upperFirst(text.toLowerCase()) : upperFirst(text);
  };
  const stripRow = (text) => String(text || "").replace(/\s+/g, " ").trim()
    // Перенос слова из PDF: «надеж- ность» → «надежность».
    .replace(/([а-яё])-\s+([а-яё])/g, "$1$2")
    .replace(/^[…•–—\-\s]+/, "")
    .replace(/^Таблица\s+[0-9.]+\.?\s*/i, "")
    .replace(/^(?:Причин[аы] неисправност(?:и|ей)|Способ[ы]? устранения|Порядок работ|Метод[ы]? устранения)\s*:?\s*/i, "")
    .replace(/^[0-9]+(?:\.[0-9]+)*[.)]?\s+/, "")
    .replace(/^[а-яё]\)\s+/i, "")
    .replace(/^[…•–—\-\s]+/, "")
    // Дальше приклеилась следующая строка таблицы: «… 32 СТАРТЕР НЕ ПРОВОРАЧИВАЕТ …» или «… 32.1 Разряжены …».
    .replace(/\s+[0-9]{1,3}(?:\.[0-9]{1,2})?\s+[А-ЯЁ]{3,}[\s\S]*$/, "")
    .replace(/\s+[0-9]{1,3}\.[0-9]{1,2}\s+[А-ЯЁ][а-яё][\s\S]*$/, "")
    .trim();
  // Строка таблицы «причина + способ устранения» делится на две фразы по первому глаголу действия.
  const splitRow = (text) => {
    const row = stripRow(text);
    const found = new RegExp("^(.+?[а-яё)»])\\s+(" + FIX_VERB + "(?![а-яё]).*)$").exec(row);
    // Слипшиеся графы и соседние строки: после строчной буквы без точки идёт новое слово с прописной.
    // Оставляем только первую часть, остальное отбрасываем.
    const firstPart = (part) => part.split(/(?<=[а-яё)»])\s+(?=[А-ЯЁ][а-яё])/)[0].replace(/[.;,:]+$/, "").trim();
    const cause = sentenceCase(firstPart(found ? found[1] : row));
    const fix = found ? sentenceCase(firstPart(found[2])) : "";
    return { cause: cause, fix: fix };
  };
  // Годится ли фраза для показа: не длинная, без остатков нумерации таблицы и без сплошных прописных.
  // Отбрасываются и обрывки: ссылки «см.», «п. 1а», позиции деталей «(4)», размеры «М8», «S=12», сноски «*»,
  // фразы, оборванные на предлоге или союзе.
  const readable = (text) => Boolean(text) && text.length >= 12 && text.length <= 170
    && !/\s[0-9]{1,3}\.[0-9]{1,2}\s/.test(text) && !/[А-ЯЁ]{6,}/.test(text)
    && !/(?:^|\s)см\.|(?:^|\s)п\.\s*[0-9]|№|\*|\([0-9]+\)|[A-ZА-Я][0-9]+-|S\s*=|«[^»]*$|^[^«]*»/.test(text)
    && !/[,(]$/.test(text)
    && !/\s(?:по|в|на|и|или|с|к|из|от|для|при|не|а|но|что|до|за|под|над|об|о|у)$/i.test(text)
    && !/[а-яё]\)\s/i.test(text)
    // Заголовки разделов и подписи рисунков — не причина и не действие.
    && !/^(?:Рис\.?|Меры безопасности|Параметры|Возможные неисправности|Проверка технического|Метод|Способ|Общие|Примечани)/i.test(text)
    // Неснятый перенос слова и обрывок фразы из двух слов.
    && !/[а-яё]-\s/i.test(text) && text.split(/\s+/).length >= 3
    // Слипшиеся графы дают повтор слова: «подшипник подшипники».
    && !/(?:^|\s)([а-яё]{6})[а-яё]*\s+\1/i.test(text);
  // Причина не начинается с условия или указания («если…», «при…»): это уже действие.
  const causeLike = (text) => readable(text) && !/^(?:если|при |после |перед |для )/i.test(text);
  // Шаг — законченное действие: от 20 знаков и не обрывается на прилагательном без предмета.
  const stepLike = (text) => readable(text) && text.length >= 20
    && !/\s(?:исправным|исправной|новым|новой|из строя|радиальный|осевой)$/i.test(text.replace(/[.]$/, ""));
  const tidy = (text) => { const row = splitRow(text); return row.fix ? `${row.cause}. ${row.fix}` : row.cause; };

  function plainVerdict(view) {
    const verdict = { tone: "muted", title: "", what: "", todo: [], risk: "" };
    if (!view) return verdict;
    const diagnostic = view.diagnostic || {};
    const claims = (view.assessment && view.assessment.claims) || [];
    const of = (kind) => claims.filter((claim) => claim.kind === kind && claim.text).map((claim) => clean(claim.text));

    if (view.state === "normal") {
      verdict.tone = "ok";
      verdict.title = "Двигатель звучит нормально.";
      verdict.todo = [
        "Продолжайте эксплуатацию, следующая проверка по графику ТО.",
        "Если слышите посторонний шум, запишите двигатель повторно.",
      ];
      return verdict;
    }
    if (view.state === "anomaly") {
      verdict.tone = "warn";
      // Название отклонения от сервиса диагностики человеческими словами, без кода вида F10.
      const named = typeof diagnostic.anomaly_title === "string" && !/^[A-Z0-9_]+$/.test(diagnostic.anomaly_title.trim())
        ? diagnostic.anomaly_title.trim() : "";
      verdict.title = named
        ? `Звук двигателя отличается от нормы. Сервис диагностики указывает на узел «${named}». Это повод проверить, а не подтверждённая поломка.`
        : "Звук двигателя отличается от нормы. Это повод проверить, а не подтверждённая поломка.";
      if (typeof diagnostic.confidence === "number") {
        verdict.title += ` Модель уверена на ${Math.round(diagnostic.confidence * 100)} %.`;
      }
      // «Что не так» — причина из первой подходящей выдержки; её способ устранения идёт первым шагом «Что сделать».
      const steps = [];
      for (const cause of of("cause")) {
        const lead = /^[^:.]{0,80}причин[^:.]{0,80}:\s*(.+)$/i.exec(cause);
        const row = splitRow(lead ? lead[1] : cause);
        if (!verdict.what && causeLike(row.cause)) {
          verdict.what = "Скорее всего: " + lowerFirst(row.cause) + ".";
          if (stepLike(row.fix)) steps.push(dot(row.fix));
        }
      }
      for (const text of [...of("check"), ...of("repair")]) {
        const row = splitRow(text);
        // У выдержки «причина + устранение» в шаги идёт устранение; у обычной проверки — она сама.
        const step = row.fix || row.cause;
        if (stepLike(step)) steps.push(dot(step));
      }
      verdict.todo = [...new Set(steps)].slice(0, 2);
      if (!verdict.todo.length) verdict.todo = ["Проверьте двигатель по руководству, решение остаётся за механиком."];
      const risks = of("risk").map((text) => sentenceCase(text.replace(/^Риск:\s*/i, "")
        .replace(/([а-яё])-\s+([а-яё])/g, "$1$2").replace(/^[…•–—\-\s]+/, "")));
      // Сначала риск, который требует действия (остановить двигатель), иначе первый по порядку.
      const urgent = risks.find((text) => /останов|запрещ|не продолжайте|немедленно/i.test(text));
      verdict.risk = firstSentence(urgent || risks[0] || "");
      return verdict;
    }
    if (view.state === "retry_recording") {
      verdict.title = "Запись не получилась, вывода о двигателе нет.";
      verdict.todo = [
        "Запишите двигатель заново в той же точке, без постороннего шума.",
        "Загрузите новую запись, результат появится в списке проверок.",
      ];
      return verdict;
    }
    verdict.title = "Качество записи не подтверждено, вывода о двигателе нет.";
    verdict.todo = ["Проверьте качество записи вручную или запишите двигатель повторно."];
    return verdict;
  }
  window.plainVerdict = plainVerdict;

  function make(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text) node.textContent = text;
    return node;
  }

  function buildTurn(view) {
    const verdict = plainVerdict(view);
    const turn = make("article", "chat-turn verdict-turn");
    turn.dataset.tone = verdict.tone;
    turn.dataset.result = (view.diagnostic && view.diagnostic.result_id) || "";
    const bubble = make("div", "bubble-bot");
    bubble.append(make("p", "bubble-line verdict-title", verdict.title));
    // Запись принята, но с помехами (signal_quality=warning): предупреждение видно сразу под вердиктом.
    const quality = view.diagnostic && view.diagnostic.audio_quality;
    if (quality && quality.reason_code && (view.state === "normal" || view.state === "anomaly")) {
      const noise = make("p", "bubble-line verdict-noise");
      noise.append(make("span", "verdict-label", "Запись с помехами: "),
        "уверенность модели снижена. Если результат вызывает сомнения, запишите двигатель повторно.");
      bubble.append(noise);
    }
    if (verdict.what) {
      const what = make("p", "bubble-line verdict-what");
      what.append(make("span", "verdict-label", "Что не так: "), lowerFirst(verdict.what).replace(/^скорее всего: /, "скорее всего, "));
      bubble.append(what);
    }
    if (verdict.todo.length) {
      bubble.append(make("p", "bubble-line verdict-label verdict-todo-label", "Что сделать:"));
      const list = make("ol", "verdict-todo");
      verdict.todo.forEach((text) => list.append(make("li", "", text)));
      bubble.append(list);
    }
    if (verdict.risk) {
      const risk = make("p", "bubble-line verdict-risk");
      risk.append(make("span", "verdict-label", "Важно: "), lowerFirst(verdict.risk));
      bubble.append(risk);
    }
    const actions = make("div", "verdict-actions");
    const more = make("a", "button verdict-more", "Заключение подробно");
    more.href = "#/result";
    actions.append(more);
    if (view.state === "anomaly") {
      const order = make("a", "button verdict-order", "Перейти к заявке");
      order.href = "#/order";
      actions.append(order);
    }
    bubble.append(actions);
    turn.append(bubble);
    return turn;
  }

  function sync() {
    if (!document.body.classList.contains("uni")) return;
    const answers = document.getElementById("answers");
    if (!answers) return;
    const view = typeof state !== "undefined" ? state.view : null;
    const existing = answers.querySelector(":scope > .verdict-turn");
    if (!view || !view.diagnostic) {
      if (existing) existing.remove();
      if (document.body.dataset.tone) delete document.body.dataset.tone;
      return;
    }
    const resultId = view.diagnostic.result_id || "";
    // Уже на месте и от этой же проверки: ничего не меняем, иначе наблюдатель зациклится.
    if (existing && existing.dataset.result === resultId && answers.firstElementChild === existing) return;
    if (existing) existing.remove();
    const turn = buildTurn(view);
    answers.prepend(turn);
    if (document.body.dataset.tone !== turn.dataset.tone) document.body.dataset.tone = turn.dataset.tone;
  }

  document.addEventListener("DOMContentLoaded", () => {
    const observer = new MutationObserver(sync);
    ["answers", "result-body"].forEach((id) => {
      const target = document.getElementById(id);
      if (target) observer.observe(target, { childList: true });
    });
    sync();
  });
})();
