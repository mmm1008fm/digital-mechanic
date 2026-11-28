"use strict";

// Режим учебных контрактных ответов: откройте страницу с ?demo=contract.
// Подменяет fetch для маршрутов из docs/research/mvp.md, пока серверные
// вопросы, предпросмотр и заявки не подключены. PDF открываются с настоящего
// сервера. Все данные синтетические.

(function () {
  if (new URLSearchParams(window.location.search).get("demo") !== "contract") return;
  window.CONTRACT_DEMO = true;

  const realFetch = window.fetch.bind(window);
  const VEHICLE = "demo-vehicle-01";
  const MODEL = "УЧ-ДВС-А";
  const SESSIONS = {
    "demo-session-001": ["Сеанс 001 · норма", { status: "normal", quality: "pass" }],
    "demo-session-002": ["Сеанс 002 · отклонение", { status: "anomaly", quality: "pass" }],
    "demo-session-003": ["Сеанс 003 · сбой проверки", { status: "check_failed", quality: "fail" }],
    "demo-session-004": ["Сеанс 004 · отклонение, плохая запись", { status: "anomaly", quality: "fail" }],
    "demo-session-005": ["Сеанс 005 · отклонение, качество неизвестно", { status: "anomaly", quality: "unknown" }],
    "demo-session-006": ["Сеанс 006 · сервис ML недоступен (503)", { unavailable: true }],
  };

  const cite = (id, page, printed, excerpt) => ({
    citation_id: id, document_id: "demo-manual-a", document_revision: "demo-1",
    pdf_page: page, printed_page: printed, excerpt,
  });
  const C = {
    causes: cite("demo-manual-a@demo-1:p4:f26b0f1b30", 4, "2",
      "2.2. Вероятные причины повторяющегося стука: увеличенные тепловые зазоры клапанов, ослабление затяжки болтов головки цилиндров, износ толкателей."),
    checks: cite("demo-manual-a@demo-1:p4:checks", 4, "2",
      "2.3. Проверьте тепловые зазоры клапанов по таблице 3. Если зазоры в норме, проверьте момент затяжки болтов головки по таблице 4."),
    risk: cite("demo-manual-a@demo-1:p4:risk", 4, "2",
      "2.4. Риск: эксплуатация с увеличенными зазорами ускоряет износ распределительного вала."),
    intake: cite("demo-manual-a@demo-1:p5:1298118d5e", 5, "3",
      "Таблица 3. Тепловые зазоры клапанов. Параметр: Впускной клапан; Значение: 0,25–0,30; Ед.: мм; Условие: на холодном двигателе, 20 °C"),
    final: cite("demo-manual-a@demo-1:p6:3f388b148e", 6, "4",
      "Таблица 4. Момент затяжки болтов головки цилиндров. Этап: Окончательная затяжка; Момент: 190–210; Ед.: Н·м; Условие: на холодном двигателе"),
  };

  const assessment = {
    result_id: "demo-result-002",
    disposition: "answer",
    message: "Сигнал повторяющегося звука. Руководство называет вероятные причины и порядок проверок.",
    claims: [
      { kind: "cause", text: "Увеличенные тепловые зазоры клапанов или ослабление затяжки болтов головки цилиндров.", citation_ids: [C.causes.citation_id] },
      { kind: "check", text: "Сначала проверить тепловые зазоры клапанов по таблице 3, затем момент затяжки по таблице 4.", citation_ids: [C.checks.citation_id] },
      { kind: "risk", text: "Работа с увеличенными зазорами ускоряет износ распределительного вала.", citation_ids: [C.risk.citation_id] },
    ],
    citations: [C.causes, C.checks, C.risk],
  };

  function result(sessionId) {
    const [, spec] = SESSIONS[sessionId];
    const failed = spec.status === "check_failed";
    const usable = spec.quality === "pass" && !failed;
    return {
      schema_version: "1.0-draft", source: "demo",
      result_id: `demo-result-${sessionId.slice(-3)}`, session_id: sessionId, vehicle_id: VEHICLE,
      engine_model: MODEL, status: spec.status, model_version: "demo-1",
      anomaly_code: spec.status === "anomaly" && usable ? "DEMO_UNCLASSIFIED_SOUND" : null,
      anomaly_score: failed || !usable ? null : spec.status === "anomaly" ? 0.73 : 0.07,
      confidence: failed || !usable ? null : spec.status === "anomaly" ? 0.61 : 0.82,
      audio_quality: { status: spec.quality, reason_code: spec.quality === "fail" ? "DEMO_BACKGROUND_NOISE" : null },
      observations: spec.status === "anomaly" && usable ? ["Вымышленный сигнал содержит повторяющийся звуковой признак."] : [],
      failure_code: failed ? "DEMO_AUDIO_QUALITY" : null,
    };
  }

  function view(sessionId) {
    const diagnostic = result(sessionId);
    let state = diagnostic.status;
    if (diagnostic.status === "check_failed" || diagnostic.audio_quality.status === "fail") state = "retry_recording";
    else if (diagnostic.audio_quality.status === "unknown") state = "review_recording";
    const messages = {
      normal: "В этой записи модель не выявила значимых отклонений.",
      anomaly: "Модель обнаружила акустическое отклонение. Причину нужно проверить.",
      retry_recording: "Проверка не дала пригодного результата. Повторите запись.",
      review_recording: "Уточните качество записи или запишите двигатель повторно.",
    };
    return { diagnostic, state, message: messages[state], assessment: state === "anomaly" ? assessment : null, can_preview: state === "anomaly" };
  }

  function answerFor(resultId, question) {
    const text = question.toLowerCase();
    if (/(уч-двс-б|двс-б)/.test(text)) {
      return { result_id: resultId, disposition: "clarify", claims: [], citations: [],
        message: "Выбрана машина с УЧ-ДВС-А. Чтобы ответить по УЧ-ДВС-Б, выберите машину с этой моделью." };
    }
    if (/зазор/.test(text) && !/впуск|выпуск/.test(text)) {
      return { result_id: resultId, disposition: "clarify", claims: [], citations: [],
        message: "Для впускного и выпускного клапанов нормы разные. Уточните, какой клапан." };
    }
    if (/впуск/.test(text) && /зазор/.test(text)) {
      return { result_id: resultId, disposition: "answer", message: "Норматив из таблицы 3.", citations: [C.intake],
        claims: [{ kind: "norm", text: "Тепловой зазор впускного клапана 0,25–0,30 мм на холодном двигателе, 20 °C.", citation_ids: [C.intake.citation_id] }] };
    }
    if (/затяж|момент|гбц|головк/.test(text)) {
      return { result_id: resultId, disposition: "answer", message: "Окончательный этап таблицы 4 (продолжение на странице 6).", citations: [C.final],
        claims: [{ kind: "norm", text: "Окончательная затяжка болтов головки цилиндров 190–210 Н·м на холодном двигателе.", citation_ids: [C.final.citation_id] }] };
    }
    return { result_id: resultId, disposition: "abstain", claims: [], citations: [],
      message: "В подтверждённой редакции руководства для УЧ-ДВС-А нет ответа на этот вопрос. Передайте вопрос мотористу." };
  }

  // ?delivery=queued|delivered|failed|pending_reconciliation показывает другие исходы передачи.
  const deliveryMode = new URLSearchParams(window.location.search).get("delivery") || "local";
  function deliveryOutcome(status, ticket = "TKT-0001") {
    const outcomes = {
      local: { ticket_id: null, delivery_message: "Заявка сохранена локально, ТОиР не настроен.", delivery_error: null, delivery_retry: "none" },
      queued: { ticket_id: null, delivery_message: "Передача в ТОиР начата, исход ещё не записан.", delivery_error: null, delivery_retry: "allowed" },
      delivered: { ticket_id: ticket, delivery_message: `Заявка ${ticket} создана в ТОиР.`, delivery_error: null, delivery_retry: "none" },
      failed: { ticket_id: null, delivery_message: "ТОиР отклонила заявку.", delivery_error: "http 404: vehicle_id not found", delivery_retry: "allowed" },
      pending_reconciliation: { ticket_id: null, delivery_message: "Нет ответа от ТОиР. Заявка могла быть создана.", delivery_error: "network: ConnectError", delivery_retry: "confirm_duplicate_risk" },
    };
    return { delivery_status: status, ...outcomes[status] };
  }
  const previews = new Map();
  const requests = new Map();
  let requestCounter = 0;

  function json(status, body) {
    return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
  }
  function error(status, code, message, retryable = false) {
    return json(status, { error: { code, message, retryable } });
  }

  window.fetch = function (input, init = {}) {
    const url = new URL(typeof input === "string" ? input : input.url, window.location.href);
    const method = (init.method || "GET").toUpperCase();
    const path = url.pathname;
    const body = init.body ? JSON.parse(init.body) : null;

    // Подменяются только ответы API: файлы страницы (схемы двигателей и прочее) идут с сервера как обычно.
    if (!path.startsWith("/api/") || path.startsWith("/api/manuals/")) return realFetch(input, init);
    const requestMatch = path.match(/^\/api\/defect-requests\/([^/]+)(\/delivery)?$/);
    if (requestMatch) {
      const found = [...requests.values()].find((item) => item.request_id === decodeURIComponent(requestMatch[1]));
      if (!found) return error(404, "not_found", "Заявка не найдена.");
      if (!requestMatch[2] && method === "GET") return json(200, found);
      if (requestMatch[2] && method === "POST") {
        if (found.delivery_retry === "none") return json(200, found);
        if (found.delivery_retry === "confirm_duplicate_risk" && !(body && body.confirm_duplicate_risk)) {
          return error(409, "duplicate_risk", "Исход прошлой передачи неизвестен, нужна отметка о риске второй заявки.");
        }
        Object.assign(found, deliveryOutcome("delivered", "TKT-0002"));
        return json(200, found);
      }
      return error(404, "not_found", "Маршрут не найден.");
    }
    if (path === "/api/vehicles") {
      return json(200, { items: [
        { vehicle_id: VEHICLE, engine_model: MODEL, label: "Учебная машина 01" },
        { vehicle_id: "demo-vehicle-offline", engine_model: MODEL, label: "Учебная машина без связи" },
      ] });
    }
    if (path === "/api/vehicles/demo-vehicle-offline/sessions") {
      return Promise.reject(new TypeError("Failed to fetch"));
    }
    if (path === `/api/vehicles/${VEHICLE}/sessions`) {
      return json(200, { items: Object.entries(SESSIONS).map(([session_id, [label]]) => ({ session_id, label })) });
    }
    const match = path.match(/^\/api\/vehicles\/([^/]+)\/sessions\/([^/]+)(?:\/(questions|defect-preview|defect-requests))?$/);
    if (!match || match[1] !== VEHICLE || !SESSIONS[match[2]]) return error(404, "not_found", "Машина или сессия не найдена.");
    const sessionId = match[2];
    if (SESSIONS[sessionId][1].unavailable) return error(503, "ml_unavailable", "Сервис диагностики недоступен. Повторите загрузку.", true);
    const current = view(sessionId);
    const resultId = current.diagnostic.result_id;

    if (!match[3] && method === "GET") {
      const preview = previews.get(resultId);
      const confirmed = requests.get(resultId);
      return json(200, { ...current, preview_revision: preview ? preview.preview_revision : null,
        defect_request_id: confirmed ? confirmed.request_id : null });
    }
    if (body && body.result_id !== resultId) return error(409, "stale_result", "Результат сессии изменился.");

    if (match[3] === "questions" && method === "POST") {
      if (!["normal", "anomaly"].includes(current.state)) return error(409, "request_not_allowed", "Вопросы по этой записи недоступны.");
      return new Promise((resolve) => setTimeout(() => resolve(json(200, answerFor(resultId, body.question))), 300));
    }
    if (match[3] === "defect-preview" && method === "PUT") {
      if (!current.can_preview) return error(409, "request_not_allowed", "Заявка для этого результата недоступна.");
      const previous = previews.get(resultId);
      const expected = previous ? previous.preview_revision : null;
      if (body.expected_preview_revision !== expected) return error(409, "stale_preview", "Предпросмотр изменился.");
      const comment = body.comment ? ` Замечание механика: ${body.comment}` : "";
      const preview = {
        result_id: resultId,
        preview_revision: (expected || 0) + 1,
        draft: {
          summary: `Акустическое отклонение DEMO_UNCLASSIFIED_SOUND, ${MODEL}. Нужна дефектовка клапанного механизма.${comment}`,
          priority: body.priority || "priority_review",
          checks: [
            { instruction: "Проверить тепловые зазоры клапанов по таблице 3.", citations: [C.checks, C.intake] },
            { instruction: "Если зазоры в норме, проверить момент затяжки болтов головки цилиндров.", citations: [C.final] },
          ],
        },
      };
      previews.set(resultId, preview);
      return json(200, preview);
    }
    if (match[3] === "defect-requests" && method === "POST") {
      const existing = requests.get(resultId);
      if (existing) {
        return existing.payload.confirmation.preview_revision === body.preview_revision
          ? json(200, existing)
          : error(409, "already_confirmed", "Заявка уже подтверждена.");
      }
      const preview = previews.get(resultId);
      if (!preview || preview.preview_revision !== body.preview_revision) return error(409, "stale_preview", "Предпросмотр изменился.");
      requestCounter += 1;
      const requestId = `demo-request-${String(requestCounter).padStart(3, "0")}`;
      const created = {
        request_id: requestId,
        ...deliveryOutcome(deliveryMode),
        payload: {
          schema_version: "1.0-draft", kind: "defect_inspection", request_id: requestId, source: "demo",
          vehicle_id: VEHICLE, session_id: sessionId, result_id: resultId, engine_model: MODEL, model_version: "demo-1",
          summary: preview.draft.summary, priority: preview.draft.priority, checks: preview.draft.checks,
          confirmation: { actor_id: "demo-mechanic", confirmed_at: new Date().toISOString(), preview_revision: preview.preview_revision },
        },
      };
      requests.set(resultId, created);
      return json(201, created);
    }
    return error(404, "not_found", "Маршрут не найден.");
  };
})();
