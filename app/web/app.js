"use strict";

// Экран механика. Работает только через HTTP API из docs/research/mvp.md.
// Каждая смена машины или сеанса увеличивает `generation`: ответы на старые
// запросы отбрасываются и не появляются в новом контексте.

const KIND_LABELS = {
  observation: ["Что услышала диагностика", "badge-muted"],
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
const STATES = {
  normal: { css: "status-normal", icon: "✓", title: "Отклонений не обнаружено" },
  anomaly: { css: "status-anomaly", icon: "!", title: "Акустическое отклонение" },
  retry_recording: { css: "status-retry", icon: "↻", title: "Нужна повторная запись" },
  review_recording: { css: "status-review", icon: "?", title: "Качество записи не подтверждено" },
};

const state = {
  generation: 0,
  vehicles: [],
  vehicle: null,
  sessionId: null,
  view: null,
  preview: null,
  // Последняя ревизия предпросмотра на сервере. Отмена в UI её не удаляет.
  previewRevision: null,
  // Последнее сохранённое замечание механика: остаётся в поле при следующей правке.
  previewComment: "",
  request: null,
  restoring: false,
  asking: false,
  // Чат с помощником (POST …/chat). null — ещё не проверяли, false — на сервере его нет, вопросы идут в /questions.
  // В режиме подставных ответов чат не используется.
  chat: new URLSearchParams(location.search).get("demo") === "contract" ? false : null,
  // Прошлые реплики этого сеанса для помощника: сообщения механика и тексты ответов сервера.
  history: [],
  // Пояснения сервера, уже показанные в этом сеансе.
  notices: new Set(),
  orderBusy: false,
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
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function badge(text, css) {
  return el("span", { class: `badge ${css}` }, text);
}

// В плашке состояния одна-две короткие фразы. Выдержки с номерами страниц сервер дописывает в то же сообщение,
// а экран показывает их ниже полностью, поэтому здесь они не повторяются.
function headline(message) {
  if (!message) return message;
  const sentences = message.split(/(?<=[.!?])\s+/);
  const short = [];
  for (const sentence of sentences) {
    if (/руководств|выдерж|стр\.\s*\d/i.test(sentence) || short.length === 2) break;
    short.push(sentence);
  }
  return short.length ? short.join(" ") : message;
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

const sameText = (left, right) => (left || "").replace(/\s+/g, " ").trim() === (right || "").replace(/\s+/g, " ").trim();

// `shown` — текст утверждения над цитатой. Если он дословно совпадает с выдержкой, выдержка не повторяется:
// утверждение уже и есть цитата, остаются документ, редакция и страница.
function renderCitation(citation, shown) {
  const node = $("citation-template").content.firstElementChild.cloneNode(true);
  const excerpt = node.querySelector(".excerpt");
  if (typeof shown === "string" && sameText(shown, citation.excerpt)) {
    excerpt.remove();
    node.classList.add("citation-verbatim");
    node.dataset.verbatim = "true";
  } else {
    excerpt.textContent = citation.excerpt;
  }
  node.querySelector(".doc").textContent = `${citation.document_id}, ред. ${citation.document_revision}`;
  if (node.dataset.verbatim) node.querySelector(".doc").title = "Утверждение выше — дословная цитата этой страницы";
  const link = node.querySelector(".page-link");
  link.href = pdfLink(citation);
  link.textContent = `Открыть PDF, стр. ${citation.pdf_page}`;
  node.querySelector(".printed").textContent = citation.printed_page
    ? `печатная стр. ${citation.printed_page}`
    : "без печатного номера";
  // Документ и печатная страница уходят в подсказку ссылки: в строке остаются только два действия.
  link.title = `${citation.document_id}, ред. ${citation.document_revision}, ${node.querySelector(".printed").textContent}`;
  // Страница рядом с ответом: таблица собрана обратно в сетку, место ответа подсвечено.
  const view = el("div", { class: "page-view", hidden: true });
  const toggle = el("button", { class: "button page-toggle", type: "button", "aria-expanded": "false" }, "Показать страницу");
  toggle.addEventListener("click", () => togglePage(citation, toggle, view));
  node.querySelector(".citation-meta").prepend(toggle);
  node.append(view);
  checkPage(citation, node);
  return node;
}

function renderPageBlock(block) {
  if (block.kind === "heading") return el("h4", { class: "page-heading" }, block.text);
  if (block.kind === "table") {
    return el("div", { class: "page-table" },
      el("p", { class: "page-caption" }, block.caption,
        block.continued_from_page ? ` (продолжение, начало на стр. ${block.continued_from_page})` : ""),
      el("div", { class: "table-scroll" },
        el("table", {},
          el("thead", {}, el("tr", {}, block.headers.map((head) => el("th", {}, head)))),
          el("tbody", {}, block.rows.map((cells, index) =>
            el("tr", { class: block.highlighted.includes(index) ? "page-mark" : null },
              cells.map((cell) => el("td", {}, cell))))))));
  }
  return el("p", { class: block.highlighted.length ? "page-mark" : null }, block.text);
}

async function togglePage(citation, toggle, view) {
  if (!view.hidden) {
    view.hidden = true;
    toggle.setAttribute("aria-expanded", "false");
    toggle.textContent = "Показать страницу";
    return;
  }
  view.hidden = false;
  toggle.setAttribute("aria-expanded", "true");
  toggle.textContent = "Скрыть страницу";
  if (view.dataset.loaded) return;
  view.replaceChildren(el("p", { class: "spinner" }, "Загружаем страницу…"));
  const path = pdfLink(citation).replace(/\/pdf#page=(\d+)$/, "/pages/$1/text");
  try {
    const { body } = await api(`${path}?highlight=${encodeURIComponent(citation.citation_id)}`);
    const marked = body.blocks.some((block) => block.highlighted.length);
    view.replaceChildren(
      el("p", { class: "hint" }, `Текст страницы ${body.pdf_page}`,
        body.printed_page ? ` (печатная ${body.printed_page})` : "", " как он разобран из PDF. ",
        marked ? "Место ответа подсвечено. " : "Место ответа на этой странице не отмечено: сверьте по PDF. ",
        "Оригинал остаётся по ссылке «Открыть PDF»."),
      ...body.blocks.map(renderPageBlock),
      ...(body.hidden_unverified
        ? [el("p", { class: "hint" }, `Скрыто несверенных фрагментов скана: ${body.hidden_unverified}.`)]
        : []),
    );
    view.dataset.loaded = "1";
    const mark = view.querySelector(".page-mark");
    if (mark) mark.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (error) {
    view.replaceChildren(errorBox(error, null));
  }
}

// Сверяет цитату с реестром: файл на месте, хеш совпадает, редакция не выведена.
async function checkPage(citation, node) {
  const path = pdfLink(citation).replace(/\/pdf#page=(\d+)$/, "/pages/$1");
  const meta = node.querySelector(".citation-meta");
  try {
    const { body } = await api(path);
    if (body.status === "withdrawn") {
      meta.append(badge("Редакция выведена из выдачи, ссылка для истории", "badge-warn"));
    } else if (body.status !== "approved") {
      meta.append(badge("Редакция не подтверждена", "badge-warn"));
    }
  } catch (error) {
    const link = node.querySelector(".page-link");
    const text = error instanceof ApiError && error.code === "manual_unavailable"
      ? "Оригинал PDF недоступен или не совпадает с реестром. Сообщите администратору."
      : error instanceof ApiError && error.status === 404
        ? "Этой редакции или страницы нет в реестре."
        : "Не удалось проверить PDF. Проверьте сеть.";
    link.replaceWith(badge(text, "badge-bad"));
  }
}

// Строка таблицы приходит как «Таблица 3. Название. Параметр: …; Значение: …; Ед.: …; Условие: …».
// На экране она раскладывается на подписанные значения, чтобы число и единицу было видно сразу.
const TABLE_ROW = /^(Таблица\s+[0-9.]+\.\s[^:;]*?\.)\s+(.+)$/;

function claimText(text) {
  const found = TABLE_ROW.exec(text);
  const pairs = found
    ? found[2].split(/;\s+/).map((part) => /^([^:]{1,40}):\s*(.+)$/.exec(part)).filter(Boolean)
    : [];
  if (!found || pairs.length < 2 || pairs.length !== found[2].split(/;\s+/).length) {
    return el("p", { class: "claim-text" }, text);
  }
  return el("div", { class: "claim-text claim-row" },
    el("p", { class: "claim-caption" }, found[1]),
    el("dl", { class: "claim-cells" }, pairs.map((pair) =>
      el("div", {}, el("dt", {}, pair[1]), el("dd", {}, pair[2])))));
}

// Вывод сравнения с допуском — главный ответ: показывается первым и крупно, цветом, словом и значком.
function verdictBox(claim) {
  const inside = /:\s*в допуске/.test(claim.text);
  return el("div", { class: `verdict ${inside ? "verdict-ok" : "verdict-bad"}`, "data-verdict": inside ? "inside" : "outside" },
    el("span", { class: "status-icon", "aria-hidden": "true" }, inside ? "✓" : "!"),
    el("p", {}, claim.text));
}

// `brief` — заключение по сеансу: сразу видны все риски, первая причина и первая проверка,
// остальное раскрывается одной кнопкой. Риск не сворачивается никогда.
function renderAnswer(answer, question, brief = false) {
  const [label, css] = DISPOSITION_LABELS[answer.disposition] || [answer.disposition, "badge-muted"];
  const byId = new Map((answer.citations || []).map((item) => [item.citation_id, item]));
  const source = answer.claims || [];
  const seen = new Set();
  const main = new Set(source.filter((claim) => {
    if (claim.kind === "risk") return true;
    if ((claim.kind === "cause" || claim.kind === "check") && !seen.has(claim.kind)) {
      seen.add(claim.kind);
      return true;
    }
    return false;
  }));
  const verdict = source.find((claim) => claim.kind === "check" && claim.text.startsWith("Измерено "));
  const claims = source.filter((claim) => claim !== verdict).map((claim) => {
    const [kindLabel, kindCss] = KIND_LABELS[claim.kind] || [claim.kind, "badge-muted"];
    const cited = (claim.citation_ids || []).map((id) => byId.get(id)).filter(Boolean);
    return el(
      "li",
      { class: "claim", "data-kind": claim.kind, "data-main": main.has(claim) ? "1" : null },
      el("div", { class: "claim-head" }, badge(kindLabel, kindCss), claimText(claim.text)),
      cited.length
        ? el("ul", { class: "citations" }, cited.map((item) => renderCitation(item, claim.text)))
        : el("p", { class: "hint" }, claim.kind === "observation"
          // Наблюдение приходит от сервиса диагностики, страницы руководства у него и не должно быть.
          ? "Это данные диагностики, а не руководства."
          : "Источник не указан. Утверждение не подтверждено руководством."),
    );
  });
  return el(
    "article",
    { class: "answer", "data-disposition": answer.disposition },
    question ? el("p", { class: "answer-question" }, question) : null,
    // В заключении по сеансу сначала идут сами утверждения со страницами, пояснение сервера — после них.
    brief && answer.disposition === "answer" ? null : badge(label, css),
    verdict ? verdictBox(verdict) : null,
    brief && answer.disposition === "answer" ? null
      : answer.message ? el("p", { class: verdict ? "answer-message hint" : "answer-message" }, answer.message) : null,
    ...claimBlocks(claims, brief && source.length > 4 && main.size > 0 && main.size < source.length),
    brief && answer.disposition === "answer" && answer.message ? el("p", { class: "hint brief-note" }, answer.message) : null,
  );
}

function claimBlocks(claims, split) {
  if (!claims.length) return [];
  if (!split) return [el("ul", { class: "claims" }, claims)];
  // Риск первым: его нельзя пропустить.
  const shown = claims.filter((node) => node.dataset.main)
    .sort((left, right) => Number(right.dataset.kind === "risk") - Number(left.dataset.kind === "risk"));
  const rest = claims.filter((node) => !node.dataset.main);
  return [
    el("ul", { class: "claims" }, shown),
    el("details", { class: "more-claims" },
      el("summary", {}, `Ещё из руководства и диагностики: ${rest.length}`),
      el("ul", { class: "claims" }, rest)),
  ];
}

// ---------- Контекст: машина и сеанс ----------

function resetContext() {
  state.generation += 1;
  state.view = null;
  state.preview = null;
  state.previewRevision = null;
  state.previewComment = "";
  state.request = null;
  state.restoring = false;
  state.asking = false;
  state.orderBusy = false;
  state.history = [];
  state.notices = new Set();
  $("hints").hidden = true;
  $("hints").replaceChildren();
  stopVoice();
  const askButton = $("ask-form").querySelector("button");
  if (askButton) askButton.disabled = false;
  const note = $("demo-note");
  if (note) note.hidden = true;
  $("answers").replaceChildren();
  $("question").value = "";
  $("ask-panel").hidden = true;
  $("order-panel").hidden = true;
  $("order-body").replaceChildren();
  $("context-facts").hidden = true;
  syncPicks();
  return state.generation;
}

// Сбой загрузки машин виден сразу на главном экране, с кнопкой повтора, а не только внутри заключения.
function homeError(error) {
  const old = document.getElementById("home-error");
  if (old) old.remove();
  if (!error) return;
  const box = errorBox(error, loadVehicles);
  box.id = "home-error";
  $("home-lead").after(box);
}

async function loadVehicles() {
  const select = $("vehicle");
  try {
    const { body } = await api("/api/vehicles");
    homeError(null);
    state.vehicles = body.items;
    select.replaceChildren(
      el("option", { value: "" }, "Выберите машину"),
      ...body.items.map((item) => el("option", { value: item.vehicle_id }, `${item.label} · ${item.engine_model}`)),
    );
    select.disabled = false;
    syncPicks();
    $("result-body").replaceChildren(el("div", { class: "empty" }, "Выберите машину и проверку вверху экрана."));
    // Ссылка со страницы парка (?vehicle=…&session=…) открывает нужный разбор. Без ссылки экран сразу
    // показывает первую машину и её сеанс с отклонением, чтобы с первой секунды было видно заключение.
    const wanted = new URLSearchParams(location.search);
    const linked = body.items.find((item) => item.vehicle_id === wanted.get("vehicle"));
    const first = linked || body.items[0];
    syncPicks();
    if (first) {
      select.value = first.vehicle_id;
      await selectVehicle(first.vehicle_id);
      const options = [...$("session").options].filter((option) => option.value);
      const session = (linked && options.find((option) => option.value === wanted.get("session")))
        || options.find((option) => /отклон/i.test(option.textContent))
        || options[0];
      if (session) {
        $("session").value = session.value;
        await selectSession(session.value);
      }
    }
  } catch (error) {
    select.replaceChildren(el("option", {}, "Машины не загрузились"));
    syncPicks();
    $("result-body").replaceChildren(errorBox(error, loadVehicles));
    homeError(error);
  }
}

// Карточки выбора повторяют выбранное в настоящем <select>: он лежит поверх карточки прозрачным,
// поэтому на телефоне открывается системный список, а клавиатура и экранный диктор работают как с полем.
function syncPicks() {
  const vehicle = $("vehicle");
  const session = $("session");
  const chosen = (select) => select.options[select.selectedIndex];
  const vehicleItem = state.vehicles && state.vehicles.find((item) => item.vehicle_id === vehicle.value);
  $("vehicle-value").textContent = vehicleItem ? vehicleItem.label : (chosen(vehicle)?.textContent || "");
  $("vehicle-sub").textContent = vehicleItem
    ? ["двигатель " + vehicleItem.engine_model, vehicleItem.garage_no ? "гаражный " + vehicleItem.garage_no : ""].filter(Boolean).join(", ")
    : (chosen(vehicle)?.textContent || "");
  const option = chosen(session);
  $("session-value").textContent = option ? option.textContent : "";
  const meta = state.view && STATES[state.view.state];
  const sessionItem = (state.sessions || []).find((item) => item.session_id === session.value);
  $("session-sub").textContent = sessionItem && sessionItem.checked_at
    ? "Проверка " + new Date(sessionItem.checked_at).toLocaleString("ru-RU", { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" })
    : (session.value || session.disabled ? "" : "Выберите проверку");
  // Состояние точки атрибутом, а не классом status-*: класс состояния есть только у плашки заключения.
  $("session-dot").dataset.state = meta ? meta.css.replace("status-", "") : "";
  $("vehicle-pick").classList.toggle("is-disabled", vehicle.disabled);
  $("session-pick").classList.toggle("is-disabled", session.disabled);
}

async function selectVehicle(vehicleId) {
  const generation = resetContext();
  state.vehicle = state.vehicles.find((item) => item.vehicle_id === vehicleId) || null;
  state.sessionId = null;
  const select = $("session");
  select.disabled = true;
  if (!state.vehicle) {
    select.replaceChildren(el("option", {}, "Сначала выберите машину"));
    syncPicks();
    $("result-body").replaceChildren(el("div", { class: "empty" }, "Выберите машину и проверку вверху экрана."));
    return;
  }
  select.replaceChildren(el("option", {}, "Загрузка…"));
  $("result-body").replaceChildren(el("p", { class: "spinner" }, "Загружаем проверки…"));
  try {
    const { body } = await api(`/api/vehicles/${encodeURIComponent(vehicleId)}/sessions`);
    if (generation !== state.generation) return;
    state.sessions = body.items;
    select.replaceChildren(
      el("option", { value: "" }, "Выберите проверку"),
      ...body.items.map((item) => el("option", { value: item.session_id }, item.label)),
    );
    select.disabled = false;
    syncPicks();
    $("result-body").replaceChildren(el("div", { class: "empty" }, "Выберите проверку двигателя вверху экрана."));
  } catch (error) {
    if (generation !== state.generation) return;
    select.replaceChildren(el("option", {}, "Не загрузилось"));
    syncPicks();
    $("result-body").replaceChildren(errorBox(error, () => selectVehicle(vehicleId)));
  }
}

function sessionPath() {
  return `/api/vehicles/${encodeURIComponent(state.vehicle.vehicle_id)}/sessions/${encodeURIComponent(state.sessionId)}`;
}

async function selectSession(sessionId) {
  const generation = resetContext();
  state.sessionId = sessionId || null;
  if (!state.sessionId) {
    $("result-body").replaceChildren(el("div", { class: "empty" }, "Выберите проверку двигателя вверху экрана."));
    return;
  }
  $("result-body").replaceChildren(el("p", { class: "spinner" }, "Загружаем результат диагностики…"));
  try {
    const { body } = await api(sessionPath());
    if (generation !== state.generation) return;
    state.view = body;
    renderSession();
  } catch (error) {
    if (generation !== state.generation) return;
    $("result-body").replaceChildren(errorBox(error, () => selectSession(sessionId)));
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
  syncPicks();

  const parts = [statusBox(meta.css, meta.icon, meta.title, headline(view.message),
    view.state === "anomaly" ? el("a", { class: "jump", href: "#order-panel" }, "К заявке на дефектовку") : null)];
  if (view.state === "retry_recording") {
    const reason = diagnostic.failure_code || diagnostic.audio_quality.reason_code;
    parts.push(
      el("p", {}, "Заключение о двигателе по этой записи не делается. Вопросы и заявка недоступны."),
      reason ? el("p", { class: "hint" }, `Код причины: ${reason}`) : null,
      el("div", { class: "actions" },
        el("button", { class: "button primary", type: "button", onclick: showRetryInstruction }, "Как повторить запись")),
      el("div", { id: "retry-instruction" }),
    );
  } else if (view.state === "review_recording") {
    parts.push(
      el("p", {}, "Сначала проверьте качество записи вручную или запишите двигатель повторно. Заключение и заявка недоступны."),
      el("div", { class: "actions" },
        el("button", { class: "button primary", type: "button", onclick: showRetryInstruction }, "Как повторить запись")),
      el("div", { id: "retry-instruction" }),
    );
  } else {
    if (view.state === "normal") {
      parts.push(el("p", {}, "Рекомендация: продолжайте эксплуатацию, следующая диагностика по графику ТО. "
        + "Если механик слышит посторонний шум, запишите двигатель повторно."));
    }
    if (view.state === "anomaly") {
      const title = diagnostic.anomaly_title || view.anomaly_title || null;
      // Сразу под статусом: что услышала диагностика, одной строкой цифры, и напоминание, что это не диагноз.
      parts.push(
        title ? el("p", { class: "anomaly-title" }, el("strong", {}, title)) : null,
        el("div", { class: "heard" },
          el("p", { class: "heard-label" }, "Диагностика услышала"),
          diagnostic.observations.length
            ? el("ul", { class: "observations" }, diagnostic.observations.map((text) => el("li", {}, text)))
            : el("p", { class: "hint" }, "Модель не передала описание наблюдения."),
          el("div", { class: "metrics" },
            diagnostic.anomaly_code ? badge(`Код: ${diagnostic.anomaly_code}`, "badge-warn") : null,
            el("span", {}, `Оценка отклонения ${percent(diagnostic.anomaly_score)}`),
            el("span", {}, `Уверенность модели ${percent(diagnostic.confidence)}`))),
        el("p", { class: "candidate-note" }, "Это кандидат на неисправность, а не подтверждённый дефект. Решение за механиком после проверок."),
      );
    }
    if (view.assessment) {
      parts.push(el("h3", {}, "Что говорит руководство"), renderAnswer(view.assessment, null, true));
    } else if (view.state === "anomaly") {
      parts.push(el("p", { class: "hint" }, "Заключение по руководству пока не сформировано. Задайте вопрос ниже."));
    }
    $("ask-panel").hidden = false;
    loadHints();
  }
  $("result-body").replaceChildren(...parts.filter(Boolean));
  // Сервер помнит ревизию предпросмотра и подтверждённую заявку по снимку:
  // после перезагрузки страницы экран продолжает с того же места.
  if (state.previewRevision === null && Number.isInteger(view.preview_revision)) {
    state.previewRevision = view.preview_revision;
  }
  if (view.defect_request_id && !state.request) {
    state.restoring = true;
    renderOrder();
    restoreRequest(view.defect_request_id);
  } else {
    renderOrder();
  }
}

function showRetryInstruction() {
  $("retry-instruction").replaceChildren(
    statusBox("status-info", "i", "Как повторить запись",
      "Запишите двигатель заново в той же точке, без постороннего шума, и загрузите запись в НейроДВС. Новый результат появится в списке сеансов."),
  );
}

// ---------- Вопросы ----------

async function ask(event) {
  event.preventDefault();
  const question = $("question").value.trim();
  if (!question || !state.view) return;
  if (state.asking) return;
  const generation = state.generation;
  const button = event.submitter || $("ask-form").querySelector("button");
  state.asking = true;
  button.disabled = true;
  // Лента как в переписке: вопрос механика справа сразу, слева помощник «печатает…», новое внизу.
  const pending = el("article", { class: "chat-turn answer-pending" },
    el("p", { class: "answer-question" }, question),
    // Индикатор набора — готовый кусок стилей chatscope (MIT), см. vendor/chatscope-typing.css и NOTICE.
    el("div", { class: "bubble-bot typing", role: "status" },
      el("div", { class: "cs-typing-indicator" },
        el("div", { class: "cs-typing-indicator__indicator", "aria-hidden": "true" },
          el("div", { class: "cs-typing-indicator__dot" }), el("div", { class: "cs-typing-indicator__dot" }), el("div", { class: "cs-typing-indicator__dot" })),
        el("div", { class: "cs-typing-indicator__text" }, "печатает"))));
  $("answers").append(pending);
  $("question").value = "";
  pending.scrollIntoView({ block: "end", behavior: "smooth" });
  const started = performance.now();
  try {
    const reply = await askServer(question);
    if (generation !== state.generation) return;
    const node = reply.chat ? renderChatReply(reply.chat, question) : renderAnswer(reply.answer, question);
    // Время от нажатия до ответа на экране: сколько механик ждал страницу руководства.
    const seconds = (performance.now() - started) / 1000;
    node.append(el("p", { class: "hint answer-time" },
      seconds < 1
        ? `Ответ за ${Math.max(1, Math.round(seconds * 1000))} мс`
        : `Ответ за ${seconds < 10 ? seconds.toFixed(1).replace(".", ",") : Math.round(seconds)} с`));
    const turn = asBubbles(node, reply.chat || null);
    pending.replaceWith(turn);
    turn.scrollIntoView({ block: "nearest", behavior: "smooth" });
    if (reply.chat) applyChatReply(reply.chat, question);
  } catch (error) {
    if (generation !== state.generation) return;
    if (!$("question").value) $("question").value = question;
    if (error instanceof ApiError && error.code === "stale_result") {
      pending.replaceWith(statusBox("status-info", "↻", "Результат сеанса обновился",
        "Загрузите текущий результат и задайте вопрос снова.",
        el("div", { class: "actions" }, el("button", { class: "button", type: "button", onclick: () => selectSession(state.sessionId) }, "Загрузить текущий"))));
    } else {
      pending.replaceWith(errorBox(error, null));
    }
  } finally {
    // Ответ из прежнего сеанса не трогает кнопку нового: её состояние сбросил resetContext.
    if (generation === state.generation) {
      state.asking = false;
      button.disabled = false;
    }
  }
}

// ---------- Подсказки и голосовой ввод ----------

// Готовые вопросы по руководству этой машины: одно нажатие вместо набора текста в ремзоне.
async function loadHints() {
  const generation = state.generation;
  const params = new URLSearchParams({ engine_model: state.view.diagnostic.engine_model });
  const cited = new Set();
  for (const claim of (state.view.assessment && state.view.assessment.claims) || []) {
    for (const id of claim.citation_ids || []) cited.add(id);
  }
  for (const id of [...cited].slice(0, 20)) params.append("near", id);
  try {
    const { body } = await api(`/api/manuals/suggestions?${params}`);
    if (generation !== state.generation) return;
    const items = (body && body.items) || [];
    $("hints").replaceChildren(
      // Подпись чипа без тире, маркера и номера пункта из руководства («– », «• », «3.2. »); в вопрос уходит тот же очищенный текст.
      ...items.map((text) => String(text).replace(/^\s*(?:[–—•·*-]\s+|\d+(?:\.\d+)*[.)]\s+)+/, "").trim() || String(text))
        .map((text) => el("button", { class: "hint-chip", type: "button", title: text, onclick: () => askText(text) }, text)),
    );
    $("hints").hidden = items.length === 0;
  } catch (error) {
    // Подсказки необязательны: без них экран работает как раньше.
    if (generation === state.generation) $("hints").hidden = true;
  }
}

function askText(text) {
  if (state.asking) return;
  $("question").value = text;
  $("ask-form").requestSubmit();
}

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition || null;
let recognition = null;

function voiceStatus(text) {
  $("voice-status").textContent = text || "";
  $("voice-status").hidden = !text;
}

function stopVoice() {
  if (recognition) recognition.abort();
  recognition = null;
  $("voice-button").setAttribute("aria-pressed", "false");
  voiceStatus("");
}

// Диктовка вопроса: распознаёт браузер, на сервер уходит только готовый текст вопроса.
function toggleVoice() {
  if (recognition) {
    stopVoice();
    return;
  }
  const generation = state.generation;
  recognition = new Recognition();
  recognition.lang = "ru-RU";
  recognition.interimResults = true;
  recognition.maxAlternatives = 1;
  $("voice-button").setAttribute("aria-pressed", "true");
  voiceStatus("Слушаю. Скажите вопрос, например: какой зазор впускного клапана.");
  recognition.onresult = (event) => {
    if (generation !== state.generation) return;
    const result = event.results[event.results.length - 1];
    $("question").value = result[0].transcript.trim();
    if (result.isFinal) {
      stopVoice();
      // Текст остаётся в поле и уходит как обычный вопрос: механик видит, что распознано.
      if ($("question").value) $("ask-form").requestSubmit();
    }
  };
  recognition.onerror = (event) => {
    recognition = null;
    $("voice-button").setAttribute("aria-pressed", "false");
    voiceStatus(event.error === "not-allowed"
      ? "Браузер не дал доступ к микрофону. Наберите вопрос текстом."
      : "Не удалось распознать речь. Повторите или наберите вопрос текстом.");
  };
  recognition.onend = () => {
    if (!recognition) return;
    recognition = null;
    $("voice-button").setAttribute("aria-pressed", "false");
    voiceStatus("");
  };
  recognition.start();
}

const HISTORY_LIMIT = 20;
const TOOL_TITLES = {
  diagnostics: "Результат диагностики",
  search_manuals: "Поиск по руководствам",
  prepare_defect_preview: "Черновик заявки",
};

// Вопрос идёт помощнику. Если чата на сервере нет, остаётся прежний маршрут вопросов по руководству.
async function askServer(question) {
  const resultId = state.view.diagnostic.result_id;
  if (state.chat !== false) {
    try {
      const { body } = await api(`${sessionPath()}/chat`, {
        method: "POST",
        body: JSON.stringify({ result_id: resultId, message: question, history: state.history.slice(-HISTORY_LIMIT) }),
      });
      state.chat = true;
      return { chat: body };
    } catch (error) {
      // 404 без кода ошибки приложения — маршрута чата нет в этой сборке.
      const missing = error instanceof ApiError && (error.status === 404 || error.status === 405) && error.code === "http_error";
      if (!missing) throw error;
      state.chat = false;
    }
  }
  const { body } = await api(`${sessionPath()}/questions`, {
    method: "POST",
    body: JSON.stringify({ result_id: resultId, question }),
  });
  return { answer: body };
}

// Строка таблицы руководства обычной фразой: «Впускной клапан: 0,25–0,30 мм (на холодном двигателе, 20 °C)».
// Значения берутся из дословной выдержки без изменений, меняется только запись.
function plainClaim(text) {
  const found = TABLE_ROW.exec(text);
  if (!found) return text;
  const cells = new Map(found[2].split(/;\s+/).map((part) => /^([^:]{1,40}):\s*(.+)$/.exec(part)).filter(Boolean)
    .map((pair) => [pair[1].trim().toLowerCase(), pair[2].trim()]));
  const name = cells.get("параметр");
  const value = cells.get("значение");
  if (!name || !value) return text;
  const unit = cells.get("ед.") || cells.get("единица") || "";
  const when = cells.get("условие");
  return `${name}: ${value}${unit ? " " + unit : ""}${when ? ` (${when})` : ""}.`;
}

// Ответ как сообщение в переписке: вопрос справа, слева короткий текст помощника.
// Рубрики, инструменты, выдержки и ссылки на PDF свёрнуты в строку «Источники» под текстом.
function asBubbles(node, chat) {
  const answer = node.dataset.disposition;
  const question = node.querySelector(".answer-question");
  const details = [...node.children].filter((child) => child !== question);
  const claims = [...node.querySelectorAll(".claim")].filter((claim) => claim.dataset.kind !== "observation");
  const verdict = node.querySelector(".verdict p");
  const message = node.querySelector(".answer-message");
  const lines = [];
  if (chat && (chat.preview || chat.confirmed_request_id)) {
    // О заявке говорит карточка ниже, выдержки остаются в источниках.
  } else if (answer !== "answer") {
    lines.push(message ? message.textContent : "Ответа нет.");
  } else if (verdict) {
    lines.push(verdict.textContent);
  } else {
    const texts = [...new Set(claims.map((claim) => plainClaim(claim.querySelector(".claim-text")
      ? [...claim.querySelectorAll(".claim-caption, .claim-cells > div")].length
        ? `${claim.querySelector(".claim-caption").textContent} ${[...claim.querySelectorAll(".claim-cells > div")]
          .map((cell) => `${cell.querySelector("dt").textContent}: ${cell.querySelector("dd").textContent}`).join("; ")}`
        : claim.querySelector(".claim-text").textContent
      : "")).filter(Boolean))];
    lines.push(...texts.slice(0, 3));
    if (texts.length > 3) lines.push(`Ещё ${texts.length - 3} в источниках.`);
    if (!texts.length && message) lines.push(message.textContent);
  }
  const pages = [...new Set([...node.querySelectorAll(".citation")].map((citation) => {
    const link = citation.querySelector(".page-link");
    const printed = citation.querySelector(".printed");
    return `${link ? link.textContent.replace("Открыть PDF, ", "") : ""}${printed && printed.textContent ? ", " + printed.textContent : ""}`;
  }).filter(Boolean))];
  const bubble = el("div", { class: "bubble-bot" }, lines.map((line) => el("p", { class: "bubble-line" }, line)));
  if (chat && chat.preview) {
    bubble.append(el("div", { class: "chat-card" },
      el("p", {}, el("strong", {}, `Черновик заявки, версия ${chat.preview.preview_revision}`)),
      el("p", {}, "Заявка не отправлена. Проверьте черновик и подтвердите её сами."),
      el("a", { class: "button", href: "#/order" }, "Открыть черновик заявки")));
  }
  if (chat && chat.confirmed_request_id) {
    bubble.append(el("div", { class: "chat-card" },
      el("p", {}, "По этой проверке заявка уже подтверждена."),
      el("a", { class: "button", href: "#/order" }, "Открыть заявку")));
  }
  const fold = el("details", { class: "chat-sources" },
    el("summary", {}, pages.length ? `Источники: ${pages.slice(0, 2).join("; ")}${pages.length > 2 ? ` и ещё ${pages.length - 2}` : ""}` : "Подробности"),
    el("div", { class: "chat-sources-body" }, details));
  // Единый экран: источники значками «документ, с. N» со ссылкой на страницу PDF, по одному на документ и страницу.
  // Прежние виды показывают раскрывающийся блок, выбор делает plain.css по классу body.uni.
  const chips = new Map();
  for (const citation of fold.querySelectorAll(".citation")) {
    const link = citation.querySelector(".page-link");
    const href = link ? link.getAttribute("href") : "";
    const pdfPage = (/#page=(\d+)$/.exec(href || "") || [])[1];
    if (!pdfPage) continue;
    const doc = citation.querySelector(".doc").textContent.split(", ред. ");
    const printed = (/печатная стр\. (.+)$/.exec(citation.querySelector(".printed").textContent) || [])[1];
    const key = `${doc[0]}|${pdfPage}`;
    if (chips.has(key)) continue;
    chips.set(key, el("a", { class: "src-chip", target: "_blank", rel: "noopener", href, title: `Редакция ${doc[1] || ""}`.trim() },
      `${doc[0]}, с. ${pdfPage}${printed && printed !== pdfPage ? ` (печ. ${printed})` : ""}`));
  }
  if (chips.size) bubble.append(el("div", { class: "chat-chips" }, [...chips.values()]));
  // У отказа и ответа без выдержек раскрывать нечего: строка «Источники» только там, где есть страницы.
  if (pages.length) bubble.append(fold);
  node.replaceChildren(...(question ? [question] : []), bubble);
  node.classList.add("chat-turn");
  return node;
}

function renderChatReply(reply, question) {
  const node = renderAnswer(reply.answer, question);
  const tools = (reply.tools || []).map((tool) =>
    el("li", {}, el("strong", {}, tool.title || TOOL_TITLES[tool.name] || tool.name), tool.detail ? ` — ${tool.detail}` : ""));
  const extras = [
    el("p", { class: "chat-mode" },
      badge(reply.mode === "agent" ? "Ответил помощник" : "Без языковой модели", reply.mode === "agent" ? "badge-ok" : "badge-muted")),
    // Одно и то же пояснение сервера показывается в сеансе один раз, дальше остаётся только пометка режима.
    reply.notice && !state.notices.has(reply.notice) ? el("p", { class: "hint chat-notice" }, reply.notice) : null,
    tools.length ? el("ul", { class: "chat-tools hint" }, tools) : null,
    reply.preview
      ? el("p", { class: "chat-preview" },
          `Черновик заявки, версия ${reply.preview.preview_revision}, показан ниже. Заявка не отправлена: её подтверждаете вы.`)
      : null,
    reply.confirmed_request_id
      ? el("p", { class: "chat-preview" }, "По этому результату заявка уже подтверждена, она показана ниже.")
      : null,
  ].filter(Boolean);
  const anchor = node.querySelector(".answer-question");
  if (anchor) anchor.after(...extras); else node.prepend(...extras);
  return node;
}

// Предпросмотр из чата становится текущим: подтверждение и правки идут обычным путём блока заявки.
function applyChatReply(reply, question) {
  if (reply.notice) state.notices.add(reply.notice);
  state.history.push({ role: "user", content: question });
  if (reply.answer && reply.answer.message) state.history.push({ role: "assistant", content: reply.answer.message });
  state.history = state.history.slice(-HISTORY_LIMIT);
  if (reply.confirmed_request_id && !state.request) {
    state.restoring = true;
    state.preview = null;
    renderOrder();
    restoreRequest(reply.confirmed_request_id);
  } else if (reply.preview && !state.request) {
    state.preview = reply.preview;
    state.previewRevision = reply.preview.preview_revision;
    state.previewComment = "";
    state.orderBusy = false;
    renderOrder();
    $("order-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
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
      el("p", {}, "Нажмите кнопку ниже: появится черновик заявки. Его можно поправить перед отправкой."),
      el("div", { class: "actions" }, el("button", { class: "button primary", type: "button", onclick: () => savePreview() }, "Подготовить заявку")),
    );
    return;
  }
  body.replaceChildren(renderPreview());
}

function renderPreview() {
  const draft = state.preview.draft;
  const checks = (draft.checks || []).map((check) =>
    el("li", { class: "claim" }, el("p", { class: "claim-text" }, check.instruction),
      el("ul", { class: "citations" }, (check.citations || []).map((item) => renderCitation(item, check.instruction)))));
  const comment = el("textarea", { id: "preview-comment", rows: "2", maxlength: "500", placeholder: "Замечание механика (необязательно)" });
  // Замечание остаётся в поле: следующая правка предпросмотра не должна молча его стереть.
  comment.value = state.previewComment || "";
  const priority = el("select", { id: "preview-priority" },
    Object.entries(PRIORITIES).map(([value, label]) =>
      el("option", { value, selected: value === draft.priority ? true : null }, label)));
  return el("div", { class: "preview-grid" },
    el("div", { class: "preview-box" },
      el("h3", {}, `Черновик заявки, версия ${state.preview.preview_revision}`),
      el("p", {}, draft.summary),
      el("p", {}, "Приоритет: ", el("strong", {}, PRIORITIES[draft.priority] || draft.priority)),
      checks.length ? el("ul", { class: "claims" }, checks) : el("p", { class: "hint" }, "Проверок с источником нет. Нужна ручная оценка."),
    ),
    el("div", { class: "preview-box" },
      el("h3", {}, "Правка и подтверждение"),
      el("label", { class: "field" }, el("span", {}, "Замечание"), comment),
      el("label", { class: "field" }, el("span", {}, "Приоритет"), priority),
      el("div", { class: "actions" },
        el("button", { class: "button", type: "button", onclick: () => savePreview(comment.value, priority.value) }, "Сохранить изменения"),
        el("button", { class: "button danger", type: "button", onclick: cancelPreview }, "Удалить черновик")),
      el("div", { class: "actions" },
        el("button", { class: "button primary", type: "button", id: "confirm-button", onclick: confirmRequest },
          "Подтвердить и отправить")),
      el("div", { id: "order-status" }),
    ),
  );
}

async function savePreview(comment, priority) {
  const generation = state.generation;
  const payload = {
    result_id: state.view.diagnostic.result_id,
    expected_preview_revision: state.previewRevision,
  };
  // Без аргумента (первый предпросмотр, в том числе после отмены или перезагрузки) берётся сохранённое замечание.
  const text = (comment === undefined ? state.previewComment || "" : comment).trim();
  if (text) payload.comment = text;
  if (priority) payload.priority = priority;
  if (state.orderBusy) return;
  setOrderBusy(true);
  try {
    const { body } = await api(`${sessionPath()}/defect-preview`, { method: "PUT", body: JSON.stringify(payload) });
    if (generation !== state.generation) return;
    state.preview = body;
    state.previewRevision = body.preview_revision;
    state.previewComment = text;
    state.orderBusy = false;
    renderOrder();
  } catch (error) {
    if (generation !== state.generation) return;
    setOrderBusy(false);
    orderError(error);
  }
}

function setOrderBusy(busy) {
  state.orderBusy = busy;
  for (const button of $("order-body").querySelectorAll("button")) button.disabled = busy;
}

function cancelPreview() {
  if (state.orderBusy) return;
  state.preview = null;
  renderOrder();
}

async function confirmRequest() {
  const generation = state.generation;
  if (state.orderBusy) return;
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
  } catch (error) {
    if (generation !== state.generation) return;
    setOrderBusy(false);
    orderError(error);
  }
}

function orderError(error) {
  const messages = {
    stale_preview: "Предпросмотр изменился в другом окне. Загрузите текущее состояние и сформируйте предпросмотр заново.",
    stale_result: "Результат сеанса обновился. Загрузите текущий результат.",
    already_confirmed: "По этому результату заявка уже подтверждена раньше. Вторую создавать не нужно.",
    request_not_allowed: "Для этого результата заявка не допускается.",
    delivery_in_progress: "Передача уже идёт. Подождите минуту и обновите статус.",
    duplicate_risk: "Исход прошлой передачи неизвестен. Подтвердите риск второй заявки.",
  };
  const target = $("order-status") || $("order-body");
  const stale = error instanceof ApiError && (error.code === "stale_preview" || error.code === "stale_result");
  target.replaceChildren(
    error instanceof ApiError && messages[error.code]
      ? statusBox(
          "status-info",
          "i",
          error.code === "already_confirmed" ? "Заявка уже подтверждена" : "Заявка не подтверждена",
          messages[error.code],
          // Текущую версию знает только сервер: перечитываем сеанс и начинаем предпросмотр заново.
          stale
            ? el("div", { class: "actions" },
                el("button", { class: "button", type: "button", id: "reload-session", onclick: () => selectSession(state.sessionId) },
                  "Загрузить текущее состояние"))
            : null,
        )
      : errorBox(error, null),
  );
}

const DELIVERY = {
  local: { css: "status-normal", icon: "✓", title: "Сохранена без передачи в ТОиР" },
  queued: { css: "status-info", icon: "…", title: "Передача в ТОиР не завершена" },
  delivered: { css: "status-normal", icon: "✓", title: "Передана в ТОиР" },
  failed: { css: "status-error", icon: "×", title: "ТОиР отклонила заявку" },
  pending_reconciliation: { css: "status-review", icon: "?", title: "Исход передачи неизвестен" },
};
// Запасной текст, если сервер не прислал delivery_message.
const DELIVERY_TEXT = {
  local: "Заявка сохранена здесь, в систему ремонта (ТОиР) не отправлялась.",
  queued: "Попытка передачи началась, но её исход не записан. Обновите статус.",
  delivered: "ТОиР приняла заявку.",
  failed: "ТОиР отклонила заявку. Причина ниже.",
  pending_reconciliation: "Связь с ТОиР прервалась во время отправки. Заявка могла уже появиться в ТОиР.",
};

async function restoreRequest(requestId) {
  const generation = state.generation;
  try {
    const { body } = await api(`/api/defect-requests/${encodeURIComponent(requestId)}`);
    if (generation !== state.generation) return;
    state.request = { ...body, repeated: false, restored: true };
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
  const generation = state.generation;
  const button = $("refresh-delivery");
  if (button) button.disabled = true;
  try {
    const { body } = await api(`/api/defect-requests/${encodeURIComponent(state.request.request_id)}`);
    if (generation !== state.generation) return;
    state.request = { ...body, repeated: false };
    renderOrder();
  } catch (error) {
    if (generation !== state.generation) return;
    if (button) button.disabled = false;
    orderError(error);
  }
}

async function redeliver(confirmRisk) {
  const generation = state.generation;
  for (const id of ["redeliver", "redeliver-confirm"]) if ($(id)) $(id).disabled = true;
  try {
    const { body } = await api(`/api/defect-requests/${encodeURIComponent(state.request.request_id)}/delivery`, {
      method: "POST",
      body: JSON.stringify(confirmRisk ? { confirm_duplicate_risk: true } : {}),
    });
    if (generation !== state.generation) return;
    state.request = { ...body, repeated: false, redelivered: true };
    renderOrder();
  } catch (error) {
    if (generation !== state.generation) return;
    if (error instanceof ApiError && error.code === "duplicate_risk") {
      state.request = { ...state.request, delivery_retry: "confirm_duplicate_risk" };
      renderOrder();
      return;
    }
    renderOrder();
    orderError(error);
  }
}

function retryControls(request) {
  if (request.delivery_retry === "allowed") {
    return el("div", { class: "actions" },
      el("button", { class: "button primary", type: "button", id: "redeliver", onclick: () => redeliver(false) },
        "Передать в ТОиР повторно"));
  }
  if (request.delivery_retry === "confirm_duplicate_risk") {
    const agree = el("input", { type: "checkbox", id: "duplicate-risk" });
    const button = el("button", { class: "button", type: "button", id: "redeliver-confirm", disabled: true,
      onclick: () => redeliver(true) }, "Передать в ТОиР повторно");
    agree.addEventListener("change", () => { button.disabled = !agree.checked; });
    return el("div", { class: "risk-box" },
      el("p", {}, "Сначала проверьте в ТОиР, нет ли уже этой заявки (машина, сеанс, время). Если она там есть, повторно не передавайте, а сообщите номер инженеру ТОиР."),
      el("label", { class: "risk-check" }, agree,
        " Я проверил ТОиР или согласен, что там может появиться вторая заявка"),
      el("div", { class: "actions" }, button));
  }
  return null;
}

// Лист дефектовки на бумаге: механик идёт к машине с проверками и страницами, записывает, что нашёл.
function printSheet(request) {
  const payload = request.payload;
  const when = payload.confirmation && payload.confirmation.confirmed_at
    ? new Date(payload.confirmation.confirmed_at).toLocaleString("ru-RU")
    : "";
  const checks = (payload.checks || []).map((check, index) =>
    el("li", { class: "sheet-check" },
      el("p", { class: "sheet-instruction" }, `${index + 1}. ${check.instruction}`),
      el("ul", {}, (check.citations || []).map((item) =>
        el("li", {}, `${item.document_id}, редакция ${item.document_revision}, стр. ${item.pdf_page}`
          + (item.printed_page ? ` (печатная ${item.printed_page})` : "")))),
      el("p", { class: "sheet-line" }, "Что обнаружено: ____________________________________________"),
      el("p", { class: "sheet-line" }, "Измерено: ______________   В норме: да / нет")));
  const ticket = request.ticket_id || request.external_id || null;
  $("sheet").replaceChildren(
    el("h1", {}, "Лист дефектовки"),
    el("p", { class: "sheet-note" }, payload.source === "demo" ? "Учебные данные. " : "",
      "Сформирован по подтверждённой заявке. Выводы о неисправности делает механик после проверок."),
    el("table", { class: "sheet-facts" },
      el("tr", {}, el("th", {}, "Заявка"), el("td", {}, payload.request_id)),
      ticket ? el("tr", {}, el("th", {}, "Номер в ТОиР"), el("td", {}, ticket)) : null,
      el("tr", {}, el("th", {}, "Машина"), el("td", {}, payload.vehicle_id)),
      el("tr", {}, el("th", {}, "Двигатель"), el("td", {}, payload.engine_model)),
      el("tr", {}, el("th", {}, "Сеанс диагностики"), el("td", {}, `${payload.session_id}, результат ${payload.result_id}`)),
      el("tr", {}, el("th", {}, "Приоритет"), el("td", {}, PRIORITIES[payload.priority] || payload.priority)),
      el("tr", {}, el("th", {}, "Подтвердил"), el("td", {}, `${(payload.confirmation && payload.confirmation.actor_id) || ""} ${when}`))),
    el("h2", {}, "Что услышала диагностика"),
    el("p", {}, payload.summary),
    el("h2", {}, "Проверки по руководству"),
    checks.length ? el("ol", { class: "sheet-checks" }, checks)
      : el("p", {}, "Проверок с источником в руководстве нет. Нужна ручная оценка моториста."),
    el("p", { class: "sheet-sign" }, "Вывод механика: ____________________________________________________________"),
    el("p", { class: "sheet-sign" }, "Дата: ____________   Подпись: ____________________"),
  );
  $("sheet").hidden = false;
  window.print();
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
  const message = request.delivery_message || DELIVERY_TEXT[status] || "Неизвестный статус. Сообщите инженеру ТОиР.";
  const ticket = request.ticket_id || request.external_id || null;
  const note = request.repeated ? "Повтор подтверждения вернул ту же заявку, новая не создана."
    : request.restored ? "Заявка по этому результату уже подтверждена."
      : null;
  return el("div", { "data-delivery": status },
    // Длинный номер не в заголовке: отдельной серой строкой под ним.
    statusBox("status-normal", "✓", "Заявка подтверждена механиком", note,
      el("p", { class: "request-id-line" }, "Номер заявки: ", el("strong", { class: "request-id" }, request.request_id))),
    statusBox(delivery.css, delivery.icon, delivery.title, message,
      ticket ? el("p", {}, "Номер в ТОиР: ", el("strong", { class: "external-id" }, ticket)) : null,
      request.delivery_error ? el("p", { class: "delivery-reason" }, `Причина: ${request.delivery_error}`) : null),
    retryControls(request),
    el("div", { class: "actions" },
      el("button", { class: "button", type: "button", id: "print-sheet", onclick: () => printSheet(request) }, "Распечатать лист дефектовки"),
      status === "queued" ? el("button", { class: "button", type: "button", id: "refresh-delivery", onclick: refreshDelivery }, "Проверить, дошла ли заявка") : null),
    el("div", { id: "order-status" }),
    // Механику это не нужно: файл для ТОиР и проверка повтора лежат в одном сворачиваемом блоке.
    // После повтора подтверждения блок остаётся раскрытым: инженер продолжает работать в нём.
    el("details", { class: "facts-fold json-fold", open: request.repeated ? "" : null },
      el("summary", {}, "Для инженера: данные заявки"),
      el("div", { class: "actions" },
        el("button", { class: "button", type: "button", onclick: download }, "Скачать JSON"),
        // Повтор подтверждения безопасен: сервер возвращает ту же заявку и в ТОиР не отправляет.
        state.preview ? el("button", { class: "button", type: "button", onclick: confirmRequest, id: "confirm-button" }, "Повторить подтверждение") : null),
      el("pre", { class: "json", "aria-label": "Итоговый JSON заявки" }, json)),
  );
}

// ---------- Запуск ----------

document.addEventListener("DOMContentLoaded", () => {
  $("vehicle").addEventListener("change", (event) => selectVehicle(event.target.value));
  $("session").addEventListener("change", (event) => selectSession(event.target.value));
  $("ask-form").addEventListener("submit", ask);
  // Голосовой ввод выключен решением Тимофея 28.11 (кнопкой микрофона не пользуются). Код оставлен:
  // включается параметром адреса ?voice=1.
  if (Recognition && new URLSearchParams(location.search).get("voice") === "1") {
    $("voice-button").hidden = false;
    $("voice-button").addEventListener("click", toggleVoice);
  }
  if (window.CONTRACT_DEMO) $("mode-badge").hidden = false;
  loadVehicles();
});

// Полоса готовых вопросов листается вбок: колесо мыши и перетаскивание мышью (на тачпаде и телефоне работает сама).
document.addEventListener("DOMContentLoaded", () => {
  const strip = document.getElementById("hints");
  if (!strip) return;
  strip.addEventListener("wheel", (event) => {
    if (strip.scrollWidth <= strip.clientWidth || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
    strip.scrollLeft += event.deltaY;
    event.preventDefault();
  }, { passive: false });
  let startX = 0, startLeft = 0, down = false, moved = false;
  strip.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "mouse" || event.button !== 0) return;
    down = true; moved = false; startX = event.clientX; startLeft = strip.scrollLeft;
  });
  strip.addEventListener("pointermove", (event) => {
    if (!down) return;
    const dx = event.clientX - startX;
    if (!moved && Math.abs(dx) > 5) { moved = true; strip.classList.add("dragging"); }
    if (moved) strip.scrollLeft = startLeft - dx;
  });
  const stop = () => { down = false; setTimeout(() => strip.classList.remove("dragging"), 0); };
  strip.addEventListener("pointerup", stop);
  strip.addEventListener("pointerleave", stop);
  // После перетаскивания чип под курсором не нажимается.
  strip.addEventListener("click", (event) => {
    if (moved) { event.stopPropagation(); event.preventDefault(); moved = false; }
  }, true);
});
