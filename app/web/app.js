"use strict";

// Экран механика. Работает только через HTTP API из docs/research/mvp.md.
// Каждая смена машины или сеанса увеличивает `generation`: ответы на старые
// запросы отбрасываются и не появляются в новом контексте.

const KIND_LABELS = {
  observation: ["Наблюдение ML", "badge-muted"],
  cause: ["Вероятная причина", "badge-warn"],
  check: ["Проверка", "badge-info"],
  risk: ["Риск", "badge-bad"],
  repair: ["Ремонт", "badge-muted"],
  norm: ["Норматив", "badge-ok"],
};
const DISPOSITION_LABELS = {
  answer: ["Ответ по руководству", "badge-ok"],
  clarify: ["Нужно уточнение", "badge-info"],
  abstain: ["Нет подтверждённого источника", "badge-muted"],
};
const PRIORITIES = {
  routine: "Плановая",
  priority_review: "Приоритетная проверка",
  manual_assessment: "Ручная оценка",
};
// Три исхода диагностики и отдельное состояние, когда качество записи неизвестно.
const STATES = {
  normal: { css: "status-normal", icon: "✓", title: "Норма: отклонений не обнаружено", short: "норма" },
  anomaly: { css: "status-anomaly", icon: "!", title: "Неисправность: акустическое отклонение", short: "отклонение" },
  retry_recording: { css: "status-retry", icon: "↻", title: "Сбой записи. Повторите запись", short: "сбой записи" },
  review_recording: { css: "status-review", icon: "?", title: "Качество записи не подтверждено", short: "качество записи неизвестно" },
};
const KEEP_RUNNING = "Эксплуатацию можно продолжать";
const MODES = {
  agent: ["Ответил агент с языковой моделью", "badge-ok"],
  fallback: ["Без языковой модели, дословно по руководству", "badge-muted"],
};
const TOOL_TITLES = {
  diagnostics: "Диагностика",
  search_manuals: "Поиск по руководствам",
  prepare_defect_preview: "Предпросмотр заявки",
};
const GROUP_CSS = { quarantine: "badge-bad", attention: "badge-warn", no_data: "badge-muted", ready: "badge-ok" };
const TRENDS = { rising: "↑ растёт", falling: "↓ снижается", stable: "→ без изменений" };
// Предел сервера на историю чата: 20 реплик по 4000 знаков.
const HISTORY_LIMIT = 20;
const TURN_LIMIT = 4000;

const state = {
  generation: 0,
  vehicles: [],
  vehicle: null,
  sessionId: null,
  view: null,
  preview: null,
  // Последняя ревизия предпросмотра на сервере. Отмена в UI её не удаляет.
  previewRevision: null,
  request: null,
  // История проверок выбранной машины.
  vehicleHistory: null,
  // Заявка по этому результату уже подтверждена и ещё загружается.
  restoring: false,
  orderBusy: false,
  asking: false,
  // Прошлые реплики этого сеанса для агента.
  history: [],
  // Сводка парка. Загружается при первом открытии раздела.
  fleet: null,
  fleetGroup: null,
};

const $ = (id) => document.getElementById(id);

class ApiError extends Error {
  constructor(status, body) {
    const error = (body && body.error) || {};
    super(error.message || `Ошибка сервера ${status}`);
    this.status = status;
    this.code = error.code || "http_error";
    this.retryable = Boolean(error.retryable);
  }
}

class NetworkError extends Error {}

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, {
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      ...options,
    });
  } catch (error) {
    throw new NetworkError("Нет связи с сервером. Проверьте сеть и повторите.");
  }
  let body = null;
  try {
    body = await response.json();
  } catch (error) {
    body = null;
  }
  if (!response.ok) throw new ApiError(response.status, body);
  return { status: response.status, body };
}

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function badge(text, css) {
  return el("span", { class: `badge ${css}` }, text);
}

function statusBox(css, icon, title, message, ...extra) {
  return el(
    "div",
    { class: `status ${css}`, role: css.includes("error") ? "alert" : null },
    el("span", { class: "status-icon", "aria-hidden": "true" }, icon),
    el("div", {}, el("strong", {}, title), message ? el("p", {}, message) : null, ...extra),
  );
}

function errorBox(error, retry) {
  const network = error instanceof NetworkError;
  const unavailable = error instanceof ApiError && error.status === 503;
  const title = network ? "Сетевая ошибка" : unavailable ? "Сервис диагностики недоступен" : "Не удалось выполнить запрос";
  const actions = retry && (network || unavailable || error.retryable)
    ? el("div", { class: "actions" }, el("button", { class: "button", type: "button", onclick: retry }, "Повторить загрузку"))
    : null;
  return statusBox("status-error", "×", title, error.message, actions);
}

function pdfLink(citation) {
  const document_id = encodeURIComponent(citation.document_id);
  const revision = encodeURIComponent(citation.document_revision);
  return `/api/manuals/${document_id}/${revision}/pdf#page=${citation.pdf_page}`;
}

function renderCitation(citation) {
  const node = $("citation-template").content.firstElementChild.cloneNode(true);
  node.querySelector(".excerpt").textContent = citation.excerpt;
  node.querySelector(".doc").textContent = `${citation.document_id}, редакция ${citation.document_revision}`;
  const link = node.querySelector(".page-link");
  link.href = pdfLink(citation);
  link.textContent = `Открыть PDF, стр. ${citation.pdf_page}`;
  node.querySelector(".printed").textContent = citation.printed_page
    ? `печатная стр. ${citation.printed_page}`
    : "без печатного номера";
  return node;
}

function renderAnswer(answer) {
  const [label, css] = DISPOSITION_LABELS[answer.disposition] || [answer.disposition, "badge-muted"];
  const byId = new Map((answer.citations || []).map((item) => [item.citation_id, item]));
  const claims = (answer.claims || []).map((claim) => {
    const [kindLabel, kindCss] = KIND_LABELS[claim.kind] || [claim.kind, "badge-muted"];
    const cited = (claim.citation_ids || []).map((id) => byId.get(id)).filter(Boolean);
    return el(
      "li",
      { class: "claim" },
      el("div", { class: "claim-head" }, badge(kindLabel, kindCss), el("p", { class: "claim-text" }, claim.text)),
      cited.length
        ? el("ul", { class: "citations" }, cited.map(renderCitation))
        : el("p", { class: "hint" }, "Источник не указан. Утверждение не подтверждено руководством."),
    );
  });
  return el(
    "article",
    { class: "answer", "data-disposition": answer.disposition },
    badge(label, css),
    answer.message ? el("p", { class: "answer-message" }, answer.message) : null,
    claims.length ? el("ul", { class: "claims" }, claims) : null,
  );
}

// ---------- Разделы: механик и парк ----------

function showView(name) {
  const fleet = name === "fleet";
  $("mechanic-view").hidden = fleet;
  $("fleet-view").hidden = !fleet;
  $("tab-mechanic").setAttribute("aria-pressed", String(!fleet));
  $("tab-fleet").setAttribute("aria-pressed", String(fleet));
  if (fleet && !state.fleet) loadFleet();
}

// ---------- Контекст: машина и сеанс ----------

function resetContext() {
  state.generation += 1;
  state.view = null;
  state.preview = null;
  state.previewRevision = null;
  state.request = null;
  state.restoring = false;
  state.orderBusy = false;
  state.asking = false;
  state.history = [];
  $("ask-form").querySelector("button").disabled = false;
  $("answers").replaceChildren();
  $("question").value = "";
  $("ask-panel").hidden = true;
  $("order-panel").hidden = true;
  $("order-body").replaceChildren();
  $("context-facts").hidden = true;
  $("demo-note").hidden = true;
  setLoadButton(false);
  return state.generation;
}

function setLoadButton(busy) {
  const button = $("load-result");
  button.disabled = busy || !state.sessionId;
  button.textContent = busy ? "Запрашиваем результат…" : "Получить результат диагностики";
}

async function loadVehicles() {
  const select = $("vehicle");
  try {
    const { body } = await api("/api/vehicles");
    state.vehicles = body.items;
    select.replaceChildren(
      el("option", { value: "" }, "Выберите машину"),
      ...body.items.map((item) => el("option", { value: item.vehicle_id }, `${item.label} · ${item.engine_model}`)),
    );
    select.disabled = false;
    if (body.items.length === 1) {
      select.value = body.items[0].vehicle_id;
      await selectVehicle(body.items[0].vehicle_id);
    }
  } catch (error) {
    select.replaceChildren(el("option", {}, "Не загрузилось"));
    $("result-body").replaceChildren(errorBox(error, loadVehicles));
  }
}

async function selectVehicle(vehicleId) {
  state.sessionId = null;
  const generation = resetContext();
  state.vehicle = state.vehicles.find((item) => item.vehicle_id === vehicleId) || null;
  const select = $("session");
  select.disabled = true;
  $("history-panel").hidden = true;
  if (!state.vehicle) {
    select.replaceChildren(el("option", {}, "Сначала выберите машину"));
    $("result-body").replaceChildren(el("div", { class: "empty" }, "Выберите машину и сеанс."));
    return;
  }
  select.replaceChildren(el("option", {}, "Загрузка…"));
  $("result-body").replaceChildren(el("p", { class: "spinner" }, "Загружаем сеансы…"));
  loadHistory();
  try {
    const { body } = await api(`/api/vehicles/${encodeURIComponent(vehicleId)}/sessions`);
    if (generation !== state.generation) return;
    select.replaceChildren(
      el("option", { value: "" }, "Выберите сеанс"),
      ...body.items.map((item) => el("option", { value: item.session_id }, item.label)),
    );
    select.disabled = false;
    $("result-body").replaceChildren(el("div", { class: "empty" }, "Выберите сеанс диагностики."));
  } catch (error) {
    if (generation !== state.generation) return;
    select.replaceChildren(el("option", {}, "Не загрузилось"));
    $("result-body").replaceChildren(errorBox(error, () => selectVehicle(vehicleId)));
  }
}

function sessionPath() {
  return `/api/vehicles/${encodeURIComponent(state.vehicle.vehicle_id)}/sessions/${encodeURIComponent(state.sessionId)}`;
}

// Выбор сеанса результат не запрашивает: его запрашивает кнопка «Получить результат диагностики».
function selectSession(sessionId) {
  state.sessionId = sessionId || null;
  resetContext();
  $("result-body").replaceChildren(el("div", { class: "empty" },
    state.sessionId ? "Сеанс выбран. Нажмите «Получить результат диагностики»." : "Выберите сеанс диагностики."));
  markHistory();
}

async function loadResult() {
  if (!state.vehicle || !state.sessionId) return;
  const generation = resetContext();
  setLoadButton(true);
  $("result-body").replaceChildren(el("p", { class: "spinner" }, "Запрашиваем результат диагностики…"));
  try {
    const { body } = await api(sessionPath());
    if (generation !== state.generation) return;
    state.view = body;
    setLoadButton(false);
    renderSession();
    // На телефоне результат ниже кнопки: прокручиваем к нему.
    $("result-title").scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (error) {
    if (generation !== state.generation) return;
    setLoadButton(false);
    $("result-body").replaceChildren(errorBox(error, loadResult));
  }
}

// ---------- Заключение ----------

function percent(value) {
  return value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
}

function renderSession() {
  const view = state.view;
  const diagnostic = view.diagnostic;
  const meta = STATES[view.state] || STATES.review_recording;
  $("fact-model").textContent = diagnostic.engine_model;
  $("fact-result").textContent = diagnostic.result_id;
  $("fact-ml").textContent = diagnostic.model_version;
  $("context-facts").hidden = false;
  $("demo-note").hidden = diagnostic.source !== "demo";

  // Вывод для нормы виден всегда, даже если сервер изменит текст сообщения.
  const message = view.state === "normal" && !view.message.includes(KEEP_RUNNING)
    ? `${view.message} ${KEEP_RUNNING}.`
    : view.message;
  const box = statusBox(meta.css, meta.icon, meta.title, message);
  box.dataset.state = view.state;
  const parts = [box];
  if (view.state === "retry_recording") {
    const reason = diagnostic.failure_code || diagnostic.audio_quality.reason_code;
    parts.push(
      el("p", {}, "Заключение о двигателе по этой записи не делается. Чат и заявка заблокированы до новой записи."),
      diagnostic.failure_reason ? el("p", { class: "hint" }, `Причина: ${diagnostic.failure_reason}`) : null,
      reason ? el("p", { class: "hint" }, `Код причины: ${reason}`) : null,
      el("div", { class: "actions" },
        el("button", { class: "button primary", type: "button", onclick: showRetryInstruction }, "Повторить запись")),
      el("div", { id: "retry-instruction" }),
    );
  } else if (view.state === "review_recording") {
    parts.push(
      el("p", {}, "Сначала проверьте качество записи вручную или запишите двигатель повторно. Чат и заявка заблокированы."),
      el("div", { class: "actions" },
        el("button", { class: "button", type: "button", onclick: showRetryInstruction }, "Повторить запись")),
      el("div", { id: "retry-instruction" }),
    );
  } else {
    if (view.state === "anomaly") {
      parts.push(
        diagnostic.anomaly_title ? el("p", { class: "anomaly-title" }, el("strong", {}, diagnostic.anomaly_title)) : null,
        el("div", { class: "metrics" },
          diagnostic.anomaly_code ? badge(`Код: ${diagnostic.anomaly_code}`, "badge-warn") : null,
          el("span", {}, `Оценка отклонения ${percent(diagnostic.anomaly_score)}`),
          el("span", {}, `Уверенность модели ${percent(diagnostic.confidence)}`)),
        el("h3", {}, "Наблюдение ML"),
        diagnostic.observations.length
          ? el("ul", { class: "observations" }, diagnostic.observations.map((text) => el("li", {}, text)))
          : el("p", { class: "hint" }, "Модель не передала описание наблюдения."),
        el("p", { class: "hint" }, "Это кандидат на неисправность, а не подтверждённый дефект."),
      );
    }
    if (view.assessment) {
      parts.push(el("h3", {}, "Заключение по руководству"), renderAnswer(view.assessment));
    } else if (view.state === "anomaly") {
      parts.push(el("p", { class: "hint" }, "Заключение по руководству не сформировано. Задайте вопрос в чате."));
    }
    if (view.state === "anomaly") {
      parts.push(el("p", { class: "next-step" }, "Дальше: уточните детали в чате и оформите заявку на дефектовку ниже."));
    }
    $("ask-panel").hidden = false;
  }
  $("result-body").replaceChildren(...parts.filter(Boolean));
  // Сервер помнит ревизию предпросмотра и подтверждённую заявку по этому результату:
  // после перезагрузки страницы экран продолжает с того же места.
  state.previewRevision = Number.isInteger(view.preview_revision) ? view.preview_revision : null;
  if (view.defect_request_id) {
    state.restoring = true;
    renderOrder();
    restoreRequest(view.defect_request_id);
  } else {
    renderOrder();
  }
  markHistory();
}

function showRetryInstruction() {
  $("retry-instruction").replaceChildren(
    statusBox("status-info", "i", "Как повторить запись",
      "Запишите двигатель заново в той же точке, без постороннего шума, и загрузите запись в НейроДВС. Новый результат появится в списке сеансов."),
  );
}

// ---------- Чат с агентом ----------

function chatMessage(css, ...children) {
  const node = el("div", { class: `chat-msg ${css}` }, ...children);
  $("answers").append(node);
  node.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return node;
}

// В режиме учебных контрактных ответов чата нет: вопрос идёт прежним маршрутом вопросов по руководству.
async function askServer(question) {
  const resultId = state.view.diagnostic.result_id;
  if (window.CONTRACT_DEMO) {
    const { body } = await api(`${sessionPath()}/questions`, {
      method: "POST",
      body: JSON.stringify({ result_id: resultId, question }),
    });
    return { answer: body };
  }
  const { body } = await api(`${sessionPath()}/chat`, {
    method: "POST",
    body: JSON.stringify({ result_id: resultId, message: question, history: state.history.slice(-HISTORY_LIMIT) }),
  });
  return body;
}

function renderChatReply(reply) {
  const node = renderAnswer(reply.answer);
  const extras = [];
  if (reply.mode) {
    const [label, css] = MODES[reply.mode] || [reply.mode, "badge-muted"];
    const mode = badge(label, css);
    mode.dataset.mode = reply.mode;
    extras.push(el("p", { class: "chat-mode" }, "Режим: ", mode));
  }
  if (reply.notice) extras.push(el("p", { class: "hint chat-notice" }, reply.notice));
  if (reply.tools) {
    extras.push(reply.tools.length
      ? el("div", { class: "chat-tools" },
          el("p", { class: "hint" }, "Агент вызвал инструменты:"),
          el("ul", {}, reply.tools.map((tool) =>
            el("li", { "data-tool": tool.name },
              el("strong", {}, tool.title || TOOL_TITLES[tool.name] || tool.name), tool.detail ? ` — ${tool.detail}` : ""))))
      : el("p", { class: "hint chat-tools" }, "Инструменты агента не вызывались."));
  }
  if (reply.preview) {
    extras.push(el("p", { class: "chat-preview" },
      `Агент подготовил предпросмотр заявки, версия ${reply.preview.preview_revision}. Он показан в блоке заявки. `
      + "Заявка не отправлена: её подтверждаете вы."));
  }
  if (reply.confirmed_request_id) {
    extras.push(el("p", { class: "chat-preview" }, "По этому результату заявка уже подтверждена. Она показана в блоке заявки."));
  }
  node.append(...extras);
  return node;
}

// Предпросмотр из чата становится текущим: правки и подтверждение идут через блок заявки.
function applyChatReply(reply, question) {
  state.history.push({ role: "user", content: question.slice(0, TURN_LIMIT) });
  if (reply.answer && reply.answer.message) {
    state.history.push({ role: "assistant", content: reply.answer.message.slice(0, TURN_LIMIT) });
  }
  state.history = state.history.slice(-HISTORY_LIMIT);
  if (state.request || state.restoring) return;
  if (reply.confirmed_request_id) {
    state.restoring = true;
    state.preview = null;
    renderOrder();
    restoreRequest(reply.confirmed_request_id);
  } else if (reply.preview) {
    state.preview = reply.preview;
    state.previewRevision = reply.preview.preview_revision;
    state.orderBusy = false;
    renderOrder();
    $("order-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
}

async function ask(event) {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question || !state.view || state.asking) return;
  const generation = state.generation;
  const button = $("ask-form").querySelector("button");
  state.asking = true;
  button.disabled = true;
  chatMessage("chat-user", el("p", {}, question));
  $("question").value = "";
  const pending = chatMessage("chat-agent", el("p", { class: "spinner" }, "Помощник ищет ответ…"));
  try {
    const reply = await askServer(question);
    if (generation !== state.generation) return;
    pending.replaceChildren(renderChatReply(reply));
    applyChatReply(reply, question);
  } catch (error) {
    if (generation !== state.generation) return;
    $("question").value = question;
    if (error instanceof ApiError && error.code === "stale_result") {
      pending.replaceChildren(statusBox("status-info", "↻", "Результат сеанса обновился",
        "Получите текущий результат и задайте вопрос снова.",
        el("div", { class: "actions" }, el("button", { class: "button", type: "button", onclick: loadResult }, "Получить текущий результат"))));
    } else {
      pending.replaceChildren(errorBox(error, null));
    }
  } finally {
    if (generation === state.generation) {
      state.asking = false;
      button.disabled = false;
      pending.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }
}

// ---------- Заявка ----------

function renderOrder() {
  const panel = $("order-panel");
  const body = $("order-body");
  if (!state.view || !state.view.can_preview) {
    panel.hidden = true;
    return;
  }
  panel.hidden = false;
  if (state.request) {
    body.replaceChildren(renderConfirmed());
    return;
  }
  if (state.restoring) {
    body.replaceChildren(el("p", { class: "spinner" }, "По этому результату уже есть подтверждённая заявка, загружаем её…"));
    return;
  }
  if (!state.preview) {
    body.replaceChildren(
      el("p", {}, "Сформируйте предпросмотр заявки. В ТОиР ничего не уходит до явного подтверждения."),
      el("div", { class: "actions" }, el("button", { class: "button primary", type: "button", onclick: () => savePreview() }, "Сформировать предпросмотр")),
      el("div", { id: "order-status" }),
    );
    return;
  }
  body.replaceChildren(renderPreview());
}

function renderPreview() {
  const draft = state.preview.draft;
  const checks = (draft.checks || []).map((check) =>
    el("li", { class: "claim" }, el("p", { class: "claim-text" }, check.instruction),
      el("ul", { class: "citations" }, (check.citations || []).map(renderCitation))));
  const comment = el("textarea", { id: "preview-comment", rows: "2", maxlength: "500", placeholder: "Замечание механика (необязательно)" });
  const priority = el("select", { id: "preview-priority" },
    Object.entries(PRIORITIES).map(([value, label]) =>
      el("option", { value, selected: value === draft.priority ? true : null }, label)));
  return el("div", { class: "preview-grid" },
    el("div", { class: "preview-box" },
      el("h3", {}, `Предпросмотр, версия ${state.preview.preview_revision}`),
      el("p", {}, draft.summary),
      el("p", {}, "Приоритет: ", el("strong", {}, PRIORITIES[draft.priority] || draft.priority)),
      checks.length ? el("ul", { class: "claims" }, checks) : el("p", { class: "hint" }, "Проверок с источником нет. Нужна ручная оценка."),
    ),
    el("div", { class: "preview-box" },
      el("h3", {}, "Правка и подтверждение"),
      el("label", { class: "field" }, el("span", {}, "Замечание"), comment),
      el("label", { class: "field" }, el("span", {}, "Приоритет"), priority),
      el("div", { class: "actions" },
        el("button", { class: "button", type: "button", onclick: () => savePreview(comment.value, priority.value) }, "Обновить предпросмотр"),
        el("button", { class: "button danger", type: "button", onclick: cancelPreview }, "Отменить")),
      el("div", { class: "actions" },
        el("button", { class: "button primary", type: "button", id: "confirm-button", onclick: confirmRequest },
          `Подтвердить заявку (версия ${state.preview.preview_revision})`)),
      el("div", { id: "order-status" }),
    ),
  );
}

function setOrderBusy(busy) {
  state.orderBusy = busy;
  for (const button of $("order-body").querySelectorAll("button")) button.disabled = busy;
}

async function savePreview(comment, priority) {
  if (state.orderBusy) return;
  const generation = state.generation;
  const payload = {
    result_id: state.view.diagnostic.result_id,
    expected_preview_revision: state.previewRevision,
  };
  const text = (comment || "").trim();
  if (text) payload.comment = text;
  if (priority) payload.priority = priority;
  setOrderBusy(true);
  try {
    const { body } = await api(`${sessionPath()}/defect-preview`, { method: "PUT", body: JSON.stringify(payload) });
    if (generation !== state.generation) return;
    state.preview = body;
    state.previewRevision = body.preview_revision;
    state.orderBusy = false;
    renderOrder();
  } catch (error) {
    if (generation !== state.generation) return;
    setOrderBusy(false);
    orderError(error);
  }
}

function cancelPreview() {
  if (state.orderBusy) return;
  state.preview = null;
  renderOrder();
}

async function confirmRequest() {
  if (state.orderBusy) return;
  const generation = state.generation;
  setOrderBusy(true);
  try {
    const { status, body } = await api(`${sessionPath()}/defect-requests`, {
      method: "POST",
      body: JSON.stringify({ result_id: state.view.diagnostic.result_id, preview_revision: state.preview.preview_revision }),
    });
    if (generation !== state.generation) return;
    state.request = { ...body, repeated: status === 200 };
    state.orderBusy = false;
    renderOrder();
    loadHistory();
  } catch (error) {
    if (generation !== state.generation) return;
    setOrderBusy(false);
    orderError(error);
  }
}

function orderError(error) {
  const messages = {
    stale_preview: "Предпросмотр изменился. Получите текущий результат и сформируйте предпросмотр заново.",
    stale_result: "Результат сеанса обновился. Получите текущий результат.",
    already_confirmed: "По этому результату заявка уже подтверждена. Вторую создавать не нужно.",
    request_not_allowed: "Для этого результата заявка не допускается.",
    delivery_in_progress: "Передача уже идёт. Подождите и обновите статус.",
    duplicate_risk: "Исход прошлой передачи неизвестен. Подтвердите риск второй заявки.",
  };
  const known = error instanceof ApiError && messages[error.code];
  const reload = known && ["stale_preview", "stale_result", "already_confirmed"].includes(error.code);
  const target = $("order-status") || $("order-body");
  target.replaceChildren(
    known
      ? statusBox("status-info", "i", error.code === "already_confirmed" ? "Заявка уже подтверждена" : "Действие не выполнено",
          messages[error.code],
          reload
            ? el("div", { class: "actions" },
                el("button", { class: "button", type: "button", id: "reload-session", onclick: loadResult }, "Получить текущий результат"))
            : null)
      : errorBox(error, null),
  );
}

// Статусы передачи подтверждённой заявки в ТОиР. Текст для механика приходит с сервера в delivery_message.
const DELIVERY = {
  local: { css: "status-info", icon: "i", title: "В ТОиР не передавалась" },
  queued: { css: "status-info", icon: "…", title: "Передача в ТОиР не завершена" },
  delivered: { css: "status-normal", icon: "✓", title: "Передана в ТОиР" },
  failed: { css: "status-error", icon: "×", title: "ТОиР отклонил заявку" },
  pending_reconciliation: { css: "status-review", icon: "?", title: "Исход передачи неизвестен" },
};

async function restoreRequest(requestId) {
  const generation = state.generation;
  try {
    const { body } = await api(`/api/defect-requests/${encodeURIComponent(requestId)}`);
    if (generation !== state.generation) return;
    state.request = { ...body, restored: true };
    state.restoring = false;
    renderOrder();
  } catch (error) {
    if (generation !== state.generation) return;
    // Заявка существует, но не загрузилась: новую создавать нельзя, только повторить загрузку.
    $("order-body").replaceChildren(
      statusBox("status-info", "i", "Заявка уже подтверждена",
        "По этому результату есть подтверждённая заявка, но загрузить её не удалось. Новая заявка не создаётся."),
      errorBox(error, () => restoreRequest(requestId)),
    );
  }
}

async function refreshDelivery() {
  if (state.orderBusy) return;
  const generation = state.generation;
  setOrderBusy(true);
  try {
    const { body } = await api(`/api/defect-requests/${encodeURIComponent(state.request.request_id)}`);
    if (generation !== state.generation) return;
    state.request = body;
    state.orderBusy = false;
    renderOrder();
  } catch (error) {
    if (generation !== state.generation) return;
    setOrderBusy(false);
    orderError(error);
  }
}

// Повторная передача — только явное действие механика. Сервер сам её не повторяет.
async function redeliver(confirmRisk) {
  if (state.orderBusy) return;
  const generation = state.generation;
  setOrderBusy(true);
  try {
    const { body } = await api(`/api/defect-requests/${encodeURIComponent(state.request.request_id)}/delivery`, {
      method: "POST",
      body: JSON.stringify(confirmRisk ? { confirm_duplicate_risk: true } : {}),
    });
    if (generation !== state.generation) return;
    state.request = { ...body, redelivered: true };
    state.orderBusy = false;
    renderOrder();
  } catch (error) {
    if (generation !== state.generation) return;
    state.orderBusy = false;
    if (error instanceof ApiError && error.code === "duplicate_risk") {
      state.request = { ...state.request, delivery_retry: "confirm_duplicate_risk" };
    }
    renderOrder();
    orderError(error);
  }
}

function retryControls(request) {
  if (request.delivery_retry === "allowed") {
    return el("div", { class: "actions" },
      el("button", { class: "button primary", type: "button", id: "redeliver", onclick: () => redeliver(false) },
        "Отправить в ТОиР повторно"));
  }
  if (request.delivery_retry === "confirm_duplicate_risk") {
    const agree = el("input", { type: "checkbox", id: "duplicate-risk" });
    const button = el("button", { class: "button primary", type: "button", id: "redeliver", disabled: true,
      onclick: () => redeliver(true) }, "Отправить в ТОиР повторно");
    agree.addEventListener("change", () => { button.disabled = !agree.checked; });
    return el("div", { class: "risk-box" },
      el("p", {}, "Сначала проверьте в ТОиР, нет ли уже этой заявки. Если она там есть, повторно не отправляйте."),
      el("label", { class: "risk-check" }, agree, el("span", {}, "Я проверил ТОиР или согласен, что там может появиться вторая заявка")),
      el("div", { class: "actions" }, button));
  }
  return null;
}

function renderConfirmed() {
  const request = state.request;
  const json = JSON.stringify(request.payload, null, 2);
  const download = () => {
    const blob = new Blob([json + "\n"], { type: "application/json" });
    const link = el("a", { href: URL.createObjectURL(blob), download: `${request.request_id}.json` });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  const status = request.delivery_status;
  const delivery = DELIVERY[status] || { css: "status-review", icon: "?", title: `Статус передачи: ${status}` };
  const note = request.repeated ? "Повтор подтверждения вернул ту же заявку, новая не создана."
    : request.restored ? "Заявка по этому результату была подтверждена раньше."
      : request.redelivered ? "Повторная отправка выполнена, её исход показан ниже."
        : null;
  return el("div", { "data-delivery": status },
    statusBox("status-normal", "✓", `Заявка ${request.request_id} подтверждена`, note),
    statusBox(delivery.css, delivery.icon, delivery.title, request.delivery_message || null,
      request.ticket_id ? el("p", {}, "Номер заявки в ТОиР: ", el("strong", { class: "ticket-id" }, request.ticket_id)) : null,
      request.delivery_error ? el("p", { class: "delivery-error" }, `Ошибка передачи: ${request.delivery_error}`) : null),
    retryControls(request),
    el("div", { class: "actions" },
      el("button", { class: "button", type: "button", onclick: download }, "Скачать JSON"),
      // Повтор подтверждения безопасен: сервер возвращает ту же заявку и в ТОиР её заново не отправляет.
      state.preview ? el("button", { class: "button", type: "button", onclick: confirmRequest, id: "confirm-button" }, "Повторить подтверждение") : null,
      status === "queued" ? el("button", { class: "button", type: "button", id: "refresh-delivery", onclick: refreshDelivery }, "Обновить статус") : null),
    el("div", { id: "order-status" }),
    el("details", { class: "json-details" },
      el("summary", {}, "Итоговый JSON заявки"),
      el("pre", { class: "json", "aria-label": "Итоговый JSON заявки" }, json)),
  );
}

// ---------- История машины ----------

const SVG_NS = "http://www.w3.org/2000/svg";

function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value !== null && value !== undefined) node.setAttribute(key, value);
  }
  for (const child of children.flat()) {
    if (child) node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function decimal(value) {
  return typeof value === "number" ? value.toFixed(2).replace(".", ",") : "—";
}

function shortDate(value) {
  return value ? new Date(value).toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" }) : "";
}

function describeCheck(check) {
  const parts = [(STATES[check.state] || {}).short || "результат не получен"];
  if (check.anomaly_code) parts.push(check.anomaly_title ? `${check.anomaly_code} «${check.anomaly_title}»` : check.anomaly_code);
  if (typeof check.anomaly_score === "number") parts.push(`anomaly_score ${decimal(check.anomaly_score)}`);
  return parts.join(", ");
}

// График anomaly_score по проверкам машины: ось Y от 0 до 1, проверки идут слева направо от ранней к поздней.
// Непригодная запись оценки не имеет и отмечена крестиком на нижней оси.
function scoreChart(checks) {
  const width = 320;
  const height = 150;
  const left = 30;
  const right = 14;
  const top = 10;
  const bottom = 26;
  const plotW = width - left - right;
  const plotH = height - top - bottom;
  const x = (index) => left + (checks.length === 1 ? plotW / 2 : (plotW * index) / (checks.length - 1));
  const y = (score) => top + plotH * (1 - Math.min(1, Math.max(0, score)));
  const chart = svg("svg", { viewBox: `0 0 ${width} ${height}`, class: "score-chart", role: "img",
    "aria-label": "График anomaly_score по проверкам машины" });
  for (const [level, label] of [[0, "0"], [0.5, "0,5"], [1, "1"]]) {
    chart.append(
      svg("line", { x1: left, x2: width - right, y1: y(level), y2: y(level), class: "chart-grid" }),
      svg("text", { x: left - 6, y: y(level) + 4, class: "chart-label", "text-anchor": "end" }, label),
    );
  }
  const scored = checks.map((check, index) => ({ check, index })).filter((item) => typeof item.check.anomaly_score === "number");
  if (scored.length > 1) {
    chart.append(svg("polyline", { class: "chart-line",
      points: scored.map((item) => `${x(item.index)},${y(item.check.anomaly_score)}`).join(" ") }));
  }
  const labelEvery = Math.max(1, Math.ceil(checks.length / 6));
  checks.forEach((check, index) => {
    const hasScore = typeof check.anomaly_score === "number";
    const cx = x(index);
    const cy = hasScore ? y(check.anomaly_score) : top + plotH;
    const css = `chart-point chart-${check.state || "unknown"}${check.session_id === state.sessionId ? " chart-current" : ""}`;
    const point = hasScore
      ? svg("circle", { cx, cy, r: 5, class: css })
      : svg("path", { d: `M${cx - 4},${cy - 4} L${cx + 4},${cy + 4} M${cx - 4},${cy + 4} L${cx + 4},${cy - 4}`, class: css });
    point.dataset.session = check.session_id;
    point.append(svg("title", {}, `${check.label}: ${describeCheck(check)}`));
    chart.append(point);
    if (index % labelEvery === 0 || index === checks.length - 1) {
      const anchor = checks.length === 1 ? "middle" : index === 0 ? "start" : index === checks.length - 1 ? "end" : "middle";
      chart.append(svg("text", { x: cx, y: height - 8, class: "chart-label", "text-anchor": anchor }, shortDate(check.checked_at) || String(index + 1)));
    }
  });
  return chart;
}

async function loadHistory() {
  const vehicle = state.vehicle;
  if (!vehicle) return;
  const panel = $("history-panel");
  const body = $("history-body");
  panel.hidden = false;
  if (!state.vehicleHistory || state.vehicleHistory.vehicle.vehicle_id !== vehicle.vehicle_id) {
    state.vehicleHistory = null;
    body.replaceChildren(el("p", { class: "spinner" }, "Загружаем историю проверок…"));
  }
  try {
    const { body: history } = await api(`/api/vehicles/${encodeURIComponent(vehicle.vehicle_id)}/history`);
    if (state.vehicle !== vehicle) return;
    state.vehicleHistory = history;
    renderHistory();
  } catch (error) {
    if (state.vehicle !== vehicle) return;
    state.vehicleHistory = null;
    // В учебном контрактном режиме истории нет: блок скрывается, остальной экран работает.
    if (window.CONTRACT_DEMO) panel.hidden = true;
    else body.replaceChildren(errorBox(error, loadHistory));
  }
}

function renderHistory() {
  const history = state.vehicleHistory;
  if (!history) return;
  const checks = history.checks || [];
  const memory = history.memory || {};
  const requests = history.requests || [];
  const rows = checks.slice().reverse().map((check) =>
    el("li", { class: `history-row${check.session_id === state.sessionId ? " history-current" : ""}`, "data-session": check.session_id },
      el("button", { class: "link-button", type: "button", onclick: () => pickSession(check.session_id) }, check.label),
      el("span", { class: "hint" }, describeCheck(check))));
  $("history-body").replaceChildren(
    memory.summary ? el("p", { class: "history-summary" }, memory.summary) : null,
    checks.length
      ? el("figure", { class: "chart-box" }, scoreChart(checks),
          el("figcaption", { class: "hint" },
            "anomaly_score по проверкам, от ранней к поздней. Крестик — запись непригодна, оценки нет.",
            memory.score_trend ? ` Тенденция: ${TRENDS[memory.score_trend] || memory.score_trend}.` : ""))
      : el("p", { class: "hint" }, "Проверок у этой машины нет."),
    rows.length ? el("ol", { class: "history-list" }, rows) : null,
    el("h3", {}, `Заявки по машине: ${requests.length}`),
    requests.length
      ? el("ul", { class: "history-requests" }, requests.map((item) =>
          el("li", {}, el("strong", {}, item.request_id), ` · ${item.session_id}`,
            item.confirmed_at ? ` · ${new Date(item.confirmed_at).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" })}` : "",
            el("p", { class: "hint" }, item.summary))))
      : el("p", { class: "hint" }, "Подтверждённых заявок нет."),
  );
  for (const point of $("history-body").querySelectorAll(".chart-point")) {
    point.addEventListener("click", () => pickSession(point.dataset.session));
  }
}

function markHistory() {
  if (state.vehicleHistory) renderHistory();
}

// Выбор проверки из истории или графика: выставляет сеанс, результат по-прежнему запрашивает кнопка.
function pickSession(sessionId) {
  const select = $("session");
  if (![...select.options].some((option) => option.value === sessionId)) return;
  select.value = sessionId;
  selectSession(sessionId);
  $("load-result").scrollIntoView({ behavior: "smooth", block: "center" });
  $("load-result").focus({ preventScroll: true });
}

// ---------- Сводка парка ----------

async function loadFleet() {
  const body = $("fleet-body");
  body.replaceChildren(el("p", { class: "spinner" }, "Загружаем сводку парка…"));
  try {
    const { body: summary } = await api("/api/fleet/summary");
    state.fleet = summary;
    renderFleet();
  } catch (error) {
    state.fleet = null;
    body.replaceChildren(errorBox(error, loadFleet));
  }
}

function renderFleet() {
  const summary = state.fleet;
  const titles = Object.fromEntries(summary.groups.map((group) => [group.group, group.title]));
  const tiles = summary.groups.map((group) =>
    el("button", {
      class: `tile tile-${group.group}${state.fleetGroup === group.group ? " tile-active" : ""}`, type: "button",
      "data-group": group.group, "aria-pressed": String(state.fleetGroup === group.group),
      onclick: () => { state.fleetGroup = state.fleetGroup === group.group ? null : group.group; renderFleet(); },
    }, el("strong", {}, group.count), el("span", {}, group.title)));
  const items = summary.items.filter((item) => !state.fleetGroup || item.group === state.fleetGroup);
  $("fleet-body").replaceChildren(
    el("p", { class: "hint" }, `Машин в парке: ${summary.total}. Нажмите на группу, чтобы оставить только её.`),
    el("div", { class: "tiles" }, tiles),
    el("div", { class: "actions" }, el("button", { class: "button", type: "button", onclick: loadFleet }, "Обновить сводку")),
    el("h3", {}, state.fleetGroup ? `${titles[state.fleetGroup]}: ${items.length}` : `Все машины: ${items.length}`),
    items.length
      ? el("ul", { class: "fleet-items" }, items.map((item) => renderFleetItem(item, titles)))
      : el("p", { class: "hint" }, "В этой группе машин нет."),
    el("details", { class: "fleet-rules" },
      el("summary", {}, "Как машина попадает в группу"),
      el("ul", {}, summary.rules.map((rule) =>
        el("li", {}, badge(titles[rule.group] || rule.group, GROUP_CSS[rule.group] || "badge-muted"), " ", rule.description))),
      el("p", { class: "hint" }, "Группа назначается по результатам диагностики. Решение о выпуске машины принимает главный механик.")),
  );
}

function renderFleetItem(item, titles) {
  const vehicle = item.vehicle;
  const latest = item.latest;
  return el("li", { class: `fleet-item fleet-${item.group}`, "data-vehicle": vehicle.vehicle_id, "data-group": item.group },
    el("div", { class: "fleet-head" },
      badge(titles[item.group] || item.group, GROUP_CSS[item.group] || "badge-muted"),
      el("strong", { class: "fleet-label" }, vehicle.label),
      el("span", { class: "hint" }, vehicle.engine_model)),
    el("p", { class: "fleet-reason" }, item.reason),
    latest
      ? el("p", { class: "hint" }, `Последняя проверка: ${latest.label} · ${describeCheck(latest)}`,
          item.trend ? ` · ${TRENDS[item.trend] || item.trend}` : "")
      : el("p", { class: "hint" }, "Проверок нет."),
    el("div", { class: "actions" },
      el("button", { class: "button", type: "button", onclick: () => openVehicle(vehicle.vehicle_id, latest && latest.session_id) },
        latest ? "Открыть последнюю проверку" : "Открыть машину")),
  );
}

// Переход из сводки к машине: открывает экран механика и запрашивает результат последней проверки.
async function openVehicle(vehicleId, sessionId) {
  showView("mechanic");
  $("vehicle").value = vehicleId;
  await selectVehicle(vehicleId);
  if (!sessionId || state.vehicle === null || state.vehicle.vehicle_id !== vehicleId) return;
  const select = $("session");
  if (![...select.options].some((option) => option.value === sessionId)) return;
  select.value = sessionId;
  selectSession(sessionId);
  await loadResult();
}

// ---------- Запуск ----------

document.addEventListener("DOMContentLoaded", () => {
  $("vehicle").addEventListener("change", (event) => selectVehicle(event.target.value));
  $("session").addEventListener("change", (event) => selectSession(event.target.value));
  $("load-result").addEventListener("click", loadResult);
  $("ask-form").addEventListener("submit", ask);
  $("question").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      $("ask-form").requestSubmit();
    }
  });
  $("tab-mechanic").addEventListener("click", () => showView("mechanic"));
  $("tab-fleet").addEventListener("click", () => showView("fleet"));
  if (window.CONTRACT_DEMO) $("mode-badge").hidden = false;
  loadVehicles();
});
