"use strict";

// Экран в раскладке приложения автомобиля: главный экран машины (имя, статус, схема двигателя, быстрые
// действия, строки разделов), экран узлов (схема сверху с отметками) и история проверок с графиком.
// Логика заключения, вопросов и заявки остаётся в app.js: этот файл только читает `state` и DOM.
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const $ = (id) => document.getElementById(id);
  const svg = (tag, attrs = {}, ...kids) => {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
    kids.forEach((kid) => kid && node.appendChild(kid));
    return node;
  };

  // ---------- Схема двигателя по модели: типы, картинки и пометки в engine-types.json ----------
  // Тип выбирается по engine_model машины (рядный 6 дизель, V-образный дизель, бензиновый, общий вид).
  // Пометка ставится только на узел, который есть на картинке этого типа; остальные называются подписью.
  let CFG = null;
  const cfgReady = fetch("engine-types.json").then((r) => r.json()).then((c) => { CFG = c && c.types && c.models && c.parts ? c : null; }).catch(() => { CFG = null; });

  function engineModel() {
    const s = typeof state !== "undefined" ? state : null;
    return (s && s.view && s.view.diagnostic.engine_model) || (s && s.vehicle && s.vehicle.engine_model) || "";
  }

  // Тип схемы и описание компоновки для модели; неизвестная модель — общий вид.
  function engineType(model) {
    if (!CFG) return null;
    const rule = CFG.models.find((m) => new RegExp(m.pattern, "i").test(model || ""));
    const key = rule ? rule.type : CFG.fallback;
    return { key, ...CFG.types[key], layout: rule ? rule.layout : null };
  }

  function partList() {
    return CFG ? Object.entries(CFG.parts).map(([id, p]) => ({ id, ...p, rx: new RegExp(p.re, "i") })) : [];
  }

  function engine(active, kind, type) {
    const wrap = document.createElement("div");
    wrap.className = `engine-wrap ${kind}`;
    if (!type) return wrap;
    // Ширина строго по пропорции картинки: точки в процентах совпадают с узлами при любой высоте.
    wrap.style.aspectRatio = `${type.w} / ${type.h}`;
    wrap.style.width = `min(100%, calc(var(--engine-max) * ${type.w} / ${type.h}))`;
    const img = document.createElement("img");
    img.src = type.image; img.alt = ""; img.width = type.w; img.height = type.h; img.decoding = "async";
    // Картинка проявляется после загрузки, без вспышки пустого места.
    const ready = () => img.classList.add("is-ready");
    if (img.complete) ready(); else img.addEventListener("load", ready, { once: true });
    wrap.setAttribute("role", "img");
    const shown = partList().filter((p) => active.has(p.id) && (type.spots[p.id] || []).length);
    wrap.setAttribute("aria-label", `Схема двигателя: ${type.label}` + (shown.length ? `. Отмечено: ${names(new Set(shown.map((p) => p.id)))}` : ""));
    wrap.append(img);
    // Красная точка на каждом узле из вероятных причин: по нажатию карточка простыми словами.
    // Точки не должны перекрываться: при близости берётся другая координата узла или точка сдвигается.
    const placed = [];
    const minGap = Math.max(type.w, type.h) * 0.08;
    const far = ([x, y]) => placed.every(([px, py]) => Math.hypot(x - px, y - py) >= minGap);
    shown.forEach((part) => {
      let [x, y] = type.spots[part.id].find(far) || type.spots[part.id][0];
      for (let k = 0; k < 6 && !far([x, y]); k += 1) { x += minGap * 0.75; y += minGap * 0.35; }
      placed.push([x, y]);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "engine-dot";
      button.style.left = `${(x / type.w) * 100}%`;
      button.style.top = `${(y / type.h) * 100}%`;
      button.setAttribute("aria-label", `${part.name}: что это и что делать`);
      button.setAttribute("aria-expanded", "false");
      button.dataset.part = part.id; // по нему объёмный вид находит точку своего узла
      button.addEventListener("click", () => openPartCard(wrap, button, part));
      wrap.append(button);
    });
    return wrap;
  }

  // Карточка узла под схемой: что за узел, в чём может быть проблема, что делать.
  // Одно окно на весь экран: новое нажатие заменяет содержимое, а не добавляет второе окно.
  function partDialog() {
    let dlg = document.getElementById("part-dialog");
    if (dlg) return dlg;
    dlg = document.createElement("dialog");
    dlg.id = "part-dialog";
    dlg.className = "engine-card";
    dlg.setAttribute("aria-labelledby", "part-dialog-title");
    dlg.innerHTML = '<div class="engine-card-head"><h3 id="part-dialog-title"></h3>' +
      '<button type="button" class="engine-card-x" aria-label="Закрыть">' +
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>' +
      '<div class="engine-card-body"></div>';
    dlg.querySelector(".engine-card-x").addEventListener("click", () => dlg.close());
    // Клик мимо окна (по затемнению) закрывает его.
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
    dlg.addEventListener("close", () => {
      // Схема плавно возвращается к обычному виду.
      document.querySelectorAll(".engine-wrap.zoomed").forEach((w) => { w.classList.remove("zoomed"); w.style.transform = ""; });
      document.documentElement.classList.remove("dialog-open");
      document.querySelectorAll(".engine-dot[aria-expanded='true']").forEach((b) => {
        b.setAttribute("aria-expanded", "false");
        b.focus({ preventScroll: true });
      });
    });
    document.body.append(dlg);
    // Переход на другой экран (кнопка «Назад» браузера, ссылка) закрывает окно: оно не остаётся поверх нового экрана.
    window.addEventListener("hashchange", () => { if (dlg.open) dlg.close(); });
    window.addEventListener("popstate", () => { if (dlg.open) dlg.close(); });
    return dlg;
  }

  const ZOOM_MS = 450;

  function openPartCard(wrap, button, part) {
    const dlg = partDialog();
    const claims = (state.view && state.view.assessment && state.view.assessment.claims) || [];
    const fromCause = claims.find((c) => c.kind === "cause" && part.rx.test(c.text));
    const fromCheck = claims.find((c) => c.kind === "check" && part.rx.test(c.text));
    const row = (title, text) => {
      const p = document.createElement("p");
      const b = document.createElement("b");
      b.textContent = title;
      p.append(b, " ", text);
      return p;
    };
    dlg.dataset.part = part.id;
    dlg.querySelector("h3").textContent = part.name.charAt(0).toUpperCase() + part.name.slice(1);
    const body = dlg.querySelector(".engine-card-body");
    body.replaceChildren(
      row("Что это.", part.about || ""),
      row("В чём может быть проблема.", fromCause ? `По заключению: ${fromCause.text}` : (part.risk || "")),
      row("Что делать.", fromCheck ? fromCheck.text : (part.todo || "")));
    body.scrollTop = 0;
    document.querySelectorAll(".engine-dot").forEach((b) => b.setAttribute("aria-expanded", "false"));
    button.setAttribute("aria-expanded", "true");
    const reveal = () => {
      if (button.getAttribute("aria-expanded") !== "true") return;
      if (!dlg.open) dlg.showModal();
      document.documentElement.classList.add("dialog-open");
      dlg.querySelector(".engine-card-x").focus({ preventScroll: true });
    };
    // Схема приближается к узлу, потом открывается карточка. При «уменьшить движение» карточка открывается сразу.
    const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (still || dlg.open) { reveal(); return; }
    wrap.style.transformOrigin = `${button.style.left} ${button.style.top}`;
    wrap.classList.add("zoomed");
    wrap.style.transform = "scale(1.9)";
    setTimeout(reveal, ZOOM_MS);
  }

  const names = (active) => {
    const list = partList().filter((p) => active.has(p.id)).map((p) => p.name).join(", ");
    return list.charAt(0).toUpperCase() + list.slice(1);
  };

  // Подпись под схемой: тип, модель машины, узлы без пометки и узлы чужого типа топлива.
  function engineNote(active, type, model) {
    if (!type) return "";
    const fuelWord = { diesel: "дизельному", petrol: "бензиновому" };
    const parts = partList().filter((p) => active.has(p.id));
    const wrongFuel = parts.filter((p) => p.fuel && type.fuel && p.fuel !== type.fuel).map((p) => p.name);
    const hidden = parts.filter((p) => !wrongFuel.includes(p.name) && !(type.spots[p.id] || []).length).map((p) => p.name);
    return [
      `Схема: ${type.label}${model ? `, двигатель ${model}` : ""}.`,
      "Нарисована нейросетью: показывает, где узлы, а не ваш двигатель точь‑в‑точь.",
      hidden.length ? `На этом виде не показаны: ${hidden.join(", ")}.` : "",
      wrongFuel.length ? `Не относится к ${fuelWord[type.fuel] || "этому"} двигателю: ${wrongFuel.join(", ")}.` : "",
    ].filter(Boolean).join(" ");
  }

  // ---------- Данные из состояния app.js ----------
  function activeParts() {
    const view = typeof state !== "undefined" ? state.view : null;
    if (!view || view.state !== "anomaly") return new Set();
    // Отмечаются только узлы из вероятных причин: риски и проверки называют много узлов «на всякий случай».
    const claims = (view.assessment && view.assessment.claims) || [];
    const causes = claims.filter((c) => c.kind === "cause");
    const text = (causes.length ? causes : claims.filter((c) => c.kind === "check")).map((c) => c.text).join(" ");
    return new Set(partList().filter((p) => p.rx.test(text)).map((p) => p.id));
  }

  const pct = (v) => (v === null || v === undefined ? "—" : `${Math.round(v * 100)} %`);
  const num = (v) => (v === null || v === undefined ? "—" : v.toFixed(2).replace(".", ","));

  let lastKey = "";
  function render() {
    const view = typeof state !== "undefined" ? state.view : null;
    const vehicle = typeof state !== "undefined" ? state.vehicle : null;
    const active = activeParts();
    const key = JSON.stringify([Boolean(CFG), engineModel(), view && view.diagnostic.result_id, view && view.state, [...active],
      view && view.defect_request_id, view && view.ticket_id, typeof state !== "undefined" && state.request && state.request.request_id]);
    if (key === lastKey) return;
    lastKey = key;

    const model = engineModel();
    const type = engineType(model);
    // В списке машин у каждой видны модель двигателя и тип схемы.
    if (CFG && typeof state !== "undefined" && state.vehicles) {
      [...$("vehicle").options].forEach((option) => {
        const item = state.vehicles.find((v) => v.vehicle_id === option.value);
        if (item) option.textContent = `${item.label}, двигатель ${item.engine_model}, схема: ${engineType(item.engine_model).label}`;
      });
    }
    $("hero").replaceChildren(engine(active, "side", type));
    $("topview").replaceChildren(engine(active, "top", type));
    const note = engineNote(active, type, model);
    // На главном одна короткая строка, полное описание схемы — на экране «Где искать неисправность».
    $("hero-note").textContent = type
      ? `Схема: ${type.label}${model ? `, двигатель ${model}` : ""}. Создана нейросетью, вид условный.` +
        (active.size ? " Нажмите красную точку." : "")
      : "";
    $("nodes-note").textContent = note;
    $("home-model").textContent = vehicle ? vehicle.engine_model : "";
    $("home-model-sub").textContent = vehicle
      ? [vehicle.make, vehicle.model].filter(Boolean).join(" ") || "Учебный двигатель стенда"
      : "";

    const meta = view && typeof STATES !== "undefined" ? STATES[view.state] : null;
    const d = view && view.diagnostic;
    $("row-result").textContent = meta
      ? (view.state === "anomaly" ? `Найдено отклонение, модель уверена на ${pct(d.confidence)}`
        : view.state === "normal" ? "Отклонений нет, машину можно выпускать" : meta.title)
      : "Выберите проверку вверху";
    $("row-nodes").textContent = active.size ? names(active) : (view ? "Ничего не отмечено" : "");
    $("row-ask").textContent = view ? "Спросить о двигателе своими словами" : "";
    $("row-order").textContent = orderLine(view);
    const citations = view && view.assessment ? view.assessment.citations || [] : [];
    const docs = [...new Set(citations.map((c) => c.document_id))];
    // Без служебных кодов документов: механику важно, сколько выдержек с номером страницы.
    $("row-manual").textContent = citations.length
      ? `Выдержек с номером страницы: ${citations.length}` + (docs.length > 1 ? `, руководств: ${docs.length}` : "")
      : (view ? "Выдержек нет" : "");

    // Главное действие белым, остальные серым, как в образце.
    const lead = !view ? null : view.state === "anomaly" ? "order" : view.state === "normal" ? "ask" : "repeat";
    document.querySelectorAll(".quick-btn").forEach((b) => b.classList.toggle("lead", b.dataset.go === lead));

    // Отличие от нормы числом от 0 до 1, как на «Истории», чтобы не путать с процентом уверенности.
    // Фон чата по исходу: норма, отклонение, сбой записи или неизвестное качество.
    document.body.dataset.tone = !view ? "" : view.state === "normal" ? "ok" : view.state === "anomaly" ? "warn" : "muted";
    $("nodes-value").textContent = d ? num(d.anomaly_score) : "—";
    $("nodes-line").textContent = d
      ? `Модель уверена в выводе на ${pct(d.confidence)}.`
      : "";
    const heading = [...document.querySelectorAll("#result-body h3")].find((h) => /руководств/i.test(h.textContent));
    if (heading && heading.id !== "manual") {
      heading.id = "manual";
      if (currentRoute() === "manual" && !ALL) heading.scrollIntoView({ block: "start" });
    }
    loadHistory();
  }

  function orderLine(view) {
    if (!view) return "";
    const request = typeof state !== "undefined" ? state.request : null;
    if (view.ticket_id) return `Передана, номер ${view.ticket_id}`;
    if (request || view.defect_request_id) return "Подтверждена механиком";
    if (view.can_preview) return "Ещё не создана";
    return "Недоступна для этого сеанса";
  }

  // ---------- История проверок ----------
  let historyFor = null;
  let lastChecks = null;
  window.addEventListener("resize", () => { if (lastChecks && !$("scr-history").hidden) drawHistory(...lastChecks); });
  async function loadHistory() {
    const vehicle = typeof state !== "undefined" ? state.vehicle : null;
    if (!vehicle) { $("scr-history").hidden = true; return; }
    const sessionId = typeof state !== "undefined" ? state.sessionId : null;
    const key = vehicle.vehicle_id + "|" + sessionId;
    if (historyFor === key) return;
    historyFor = key;
    const base = `/api/vehicles/${encodeURIComponent(vehicle.vehicle_id)}`;
    let checks = null;
    try {
      const response = await fetch(`${base}/history`);
      if (response.ok) checks = (await response.json()).checks || [];
    } catch { /* соберём из сеансов ниже */ }
    // Нет маршрута истории (учебные контрактные ответы): собираем её из сеансов машины.
    if (!checks) {
      try {
        const list = await (await fetch(`${base}/sessions`)).json();
        checks = (await Promise.all((list.items || []).map(async (item) => {
          try {
            const r = await fetch(`${base}/sessions/${encodeURIComponent(item.session_id)}`);
            if (!r.ok) return { session_id: item.session_id, label: item.label, state: "error", anomaly_score: null, confidence: null };
            const v = await r.json();
            return { session_id: item.session_id, label: item.label, state: v.state,
              anomaly_score: v.diagnostic.anomaly_score, confidence: v.diagnostic.confidence };
          } catch { return null; }
        }))).filter(Boolean);
      } catch { checks = null; }
    }
    if (historyFor !== key) return;
    if (!checks || !checks.length) { $("scr-history").hidden = true; return; }
    $("scr-history").hidden = false;
    drawHistory(checks, sessionId);
  }

  function drawHistory(checks, current) {
    const scored = checks.filter((c) => typeof c.anomaly_score === "number");
    const now = scored.find((c) => c.session_id === current) || scored[scored.length - 1];
    $("hist-value").textContent = now ? num(now.anomaly_score) : "—";
    $("hist-unit").textContent = now ? ` из 1, проверка «${now.label}»` : "";
    // Ширина по контейнеру: подписи остаются 16 px и на широком экране.
    const W = Math.max(320, Math.round($("hist-chart").clientWidth || 360)), H = 220, padX = 24, top = 20, bottom = 186;
    const x = (i) => padX + (scored.length < 2 ? (W - 2 * padX) / 2 : (i * (W - 2 * padX)) / (scored.length - 1));
    const y = (v) => bottom - v * (bottom - top);
    const chart = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart-svg", role: "img",
      "aria-label": "Индекс отклонения по сеансам: " + scored.map((c) => `${c.label} ${num(c.anomaly_score)}`).join(", ") });
    [0, 0.5, 1].forEach((v) => chart.append(svg("path", { d: `M0 ${y(v)} H${W}`, class: v === 0 ? "axis" : "grid" })));
    scored.forEach((c, i) => chart.append(svg("path", { d: `M${x(i)} ${top} V${bottom}`, class: "grid v" })));
    const threshold = 0.5;
    chart.append(svg("path", { d: `M0 ${y(threshold)} H${W}`, class: "threshold" }));
    const t = svg("text", { x: 10, y: y(threshold) - 8, class: "tick start" });
    t.textContent = "граница нормы";
    chart.append(t);
    if (scored.length) {
      const line = scored.map((c, i) => `${i ? "L" : "M"}${x(i)} ${y(c.anomaly_score)}`).join(" ");
      chart.append(svg("path", { d: `${line} L${x(scored.length - 1)} ${bottom} L${x(0)} ${bottom} Z`, class: "area" }));
      chart.append(svg("path", { d: line, class: "line" }));
      scored.forEach((c, i) => {
        const bad = c.anomaly_score >= threshold;
        chart.append(svg("circle", { cx: x(i), cy: y(c.anomaly_score), r: c === now ? 6 : 4, class: bad ? "pt bad" : "pt" }));
        const label = svg("text", { x: x(i), y: H - 8, class: "tick" });
        label.textContent = String(i + 1).padStart(3, "0");
        chart.append(label);
      });
    }
    $("hist-chart").replaceChildren(chart);
    lastChecks = [checks, current];
    $("hist-list").replaceChildren(...checks.map((c) => {
      const tone = c.state === "anomaly" ? "bad" : c.state === "normal" ? "ok" : "info";
      const li = document.createElement("li");
      li.className = c.session_id === current ? "current" : "";
      li.innerHTML = `<span class="sq ${tone}" aria-hidden="true"></span><b></b><span class="nm"></span><span class="val"></span>`;
      li.querySelector("b").textContent = pct(c.confidence);
      li.querySelector(".nm").textContent = c.label;
      li.querySelector(".val").textContent = typeof c.anomaly_score === "number" ? num(c.anomaly_score) : "нет оценки";
      return li;
    }));
  }

  // ---------- Экраны с адресом: #/result, #/nodes, #/history, #/chat, #/order, #/manual ----------
  // ?view=all показывает все экраны одной страницей (обзор и сквозные проверки сценариев).
  const SCREENS = { result: "scr-result", nodes: "scr-nodes", history: "scr-history", chat: "scr-ask", order: "scr-order", manual: "scr-result", more: "scr-more" };
  const PILL = { home: "home", nodes: "nodes", history: "history", chat: "ask", more: "more" };
  const ALL = new URLSearchParams(location.search).get("view") === "all";
  // Простой вид (по умолчанию): главный экран — чат, остальное в «Ещё». Полный вид: ?full=1. Ничего не удалено, только спрятано.
  // Единый экран (по умолчанию): чат слева, панель справа. Прежние виды остаются: ?simple=1 и ?full=1.
  const QUERY = new URLSearchParams(location.search);
  const SIMPLE = !ALL && QUERY.get("simple") === "1";
  const UNI = !ALL && !SIMPLE && QUERY.get("full") !== "1";

  function currentRoute() {
    const match = location.hash.match(/^#\/(\w+)/);
    if (match && SCREENS[match[1]]) return match[1];
    return "home";
  }

  function route() {
    if (ALL) return;
    const name = currentRoute();
    document.body.dataset.route = name;
    if (name === "history" && lastChecks) requestAnimationFrame(() => drawHistory(...lastChecks));
    document.querySelectorAll(".screen").forEach((node) => node.classList.toggle("is-open", node.id === SCREENS[name]));
    document.querySelectorAll(".pill a[data-pill]").forEach((p) => p.classList.toggle("on", p.dataset.pill === (PILL[name] || "")));
    document.querySelectorAll(".row[data-row]").forEach((r) => {
      const key = r.getAttribute("href").slice(2);
      if (key === name || (name === "home" && key === "result" && matchMedia("(min-width: 1100px)").matches)) r.setAttribute("aria-current", "page");
      else r.removeAttribute("aria-current");
    });
    if (name === "manual") {
      requestAnimationFrame(() => { const heading = $("manual"); if (heading) heading.scrollIntoView({ block: "start" }); });
    } else {
      window.scrollTo(0, 0);
    }
    const title = $(SCREENS[name] || "")?.querySelector("h2");
    if (title && name !== "home") { title.setAttribute("tabindex", "-1"); title.focus({ preventScroll: true }); }
  }

  function open(name) {
    if (ALL) {
      const node = name === "manual" ? $("manual") : $(SCREENS[name]);
      if (node) node.scrollIntoView({ block: "start" });
      return;
    }
    if (location.hash === "#/" + name) route(); else location.hash = "#/" + name;
  }

  function go(target) {
    if (target === "repeat") {
      const select = $("session");
      if (select.value) select.dispatchEvent(new Event("change"));
      open("result");
      return;
    }
    if (target === "ask") { open("chat"); setTimeout(() => $("question").focus({ preventScroll: true }), 50); return; }
    open(target);
  }

  function step(delta) {
    const select = $("session");
    const options = [...select.options].filter((o) => o.value);
    const index = options.findIndex((o) => o.value === select.value);
    const next = options[index + delta];
    if (!next) return;
    select.value = next.value;
    select.dispatchEvent(new Event("change"));
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => go(b.dataset.go)));
    document.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => step(Number(b.dataset.step))));
    $("scr-nodes").hidden = false;
    cfgReady.then(() => schedule());
    const targets = ["result-body", "order-body", "answers", "vehicle", "session"].map($).filter(Boolean);
    let busy = false;
    const schedule = () => { if (busy) return; busy = true; requestAnimationFrame(() => { busy = false; render(); }); };
    const observer = new MutationObserver(schedule);
    targets.forEach((t) => observer.observe(t, { childList: true, subtree: true }));
    if (ALL) document.body.classList.add("all");
    if (UNI) {
      document.body.classList.add("uni");
      PILL.chat = "home";
      // Выбор машины и проверки переезжает в шапку чата.
      $("uni-chat-head").append($("vehicle-value"), $("vehicle-pick"), $("session-pick"), $("uni-get"));
      // Явный запрос результата по выбранной проверке (требование F2): перезапрашивает заключение у сервиса диагностики.
      $("uni-get").hidden = false;
      $("uni-get").addEventListener("click", () => {
        const select = $("session");
        if (select.value) select.dispatchEvent(new Event("change", { bubbles: true }));
      });
      // На телефоне панель под шапкой показывает статус и схему; строки и действие раскрываются кнопкой «Подробнее».
      const more = $("uni-more");
      more.addEventListener("click", () => {
        const open = document.body.classList.toggle("uni-open");
        more.setAttribute("aria-expanded", String(open));
        more.textContent = open ? "Свернуть" : "Подробнее";
      });
      $("uni-3d").addEventListener("click", () => {
        open("nodes");
        setTimeout(() => { const b = document.querySelector("#scr-nodes .e3d-toggle"); if (b && b.getAttribute("aria-pressed") !== "true") b.click(); }, 150);
      });
    }
    if (SIMPLE) {
      document.body.classList.add("simple");
      // В простом виде чат открыт на главном: «#/chat» и «#/» показывают одно и то же.
      PILL.chat = "home";
    }
    // Ссылка со страницы парка (?vehicle=…&session=…) открывает сразу заключение.
    const params = new URLSearchParams(location.search);
    if (!ALL && !location.hash && params.get("vehicle") && params.get("session")) history.replaceState(null, "", "#/result");
    window.addEventListener("hashchange", route);
    route();
    schedule();
  });
})();
