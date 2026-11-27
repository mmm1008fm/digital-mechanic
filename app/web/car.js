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

  const PARTS = [
    { id: "valves", name: "Клапаны", re: /клапан|зазор|толкател/i },
    { id: "head", name: "Головка блока", re: /головк|гбц/i },
    { id: "cam", name: "Распредвал", re: /распредел|распредвал/i },
    { id: "pistons", name: "Поршни", re: /поршн|компресси/i },
    { id: "crank", name: "Коленвал", re: /коленчат|коленвал|шатун/i },
    { id: "pan", name: "Масляный поддон", re: /поддон|уровень масла|давление масла/i },
  ];

  // ---------- Двигатель: готовая иллюстрация разреза (Wikimedia Commons, CC BY-SA 3.0, см. docs/credits.md) ----------
  // Красные пометки накладываются поверх по координатам узлов в пикселях картинки 329×558.
  // Общий вид целого двигателя: разрез рядного шестицилиндрового дизеля Mercedes-Benz OM 352
  // (Wikimedia Commons, CC BY-SA 3.0 de, см. docs/credits.md), в серых тонах. Координаты в пикселях 1600×1206.
  // Распредвал у этого двигателя в блоке и на виде не показан: для него пометки нет, только подпись списком.
  const IMG = { src: "img/engine-om352.jpg", w: 1600, h: 1206 };
  const SPOTS = {
    valves: [[644, 198], [585, 332]],
    head: [[765, 285]],
    pistons: [[615, 540]],
    crank: [[652, 720]],
    pan: [[738, 1100]],
    cam: [],
  };

  function engine(active, kind) {
    const wrap = document.createElement("div");
    wrap.className = `engine-wrap ${kind}`;
    const img = document.createElement("img");
    img.src = IMG.src; img.alt = ""; img.width = IMG.w; img.height = IMG.h; img.decoding = "async";
    // Картинка проявляется после загрузки, без вспышки пустого места.
    const ready = () => img.classList.add("is-ready");
    if (img.complete) ready(); else img.addEventListener("load", ready, { once: true });
    const overlay = svg("svg", { viewBox: `0 0 ${IMG.w} ${IMG.h}`, class: "engine-marks", role: "img",
      "aria-label": "Общий вид двигателя" + (active.size ? `. Отмечено: ${names(active)}` : "") });
    active.forEach((id) => (SPOTS[id] || []).forEach(([x, y]) => {
      overlay.append(kind === "top" ? wave(x, y) : dot(x, y));
    }));
    wrap.append(img, overlay);
    return wrap;
  }
  const sideView = (active) => engine(active, "side");
  const topView = (active) => engine(active, "top");

  function dot(x, y) {
    return svg("g", { class: "mark" }, svg("circle", { cx: x, cy: y, r: 42, class: "halo" }), svg("circle", { cx: x, cy: y, r: 25 }));
  }

  function wave(x, y) {
    const d = [-28, 0, 28].map((dx) => `M${x + dx} ${y - 38} q16 19 0 38 q-16 19 0 38`).join(" ");
    return svg("g", { class: "mark" }, svg("circle", { cx: x, cy: y, r: 70, class: "halo" }), svg("path", { d, class: "wave" }));
  }

  const names = (active) => {
    const list = PARTS.filter((p) => active.has(p.id)).map((p) => p.name.toLowerCase()).join(", ");
    return list.charAt(0).toUpperCase() + list.slice(1);
  };

  // ---------- Данные из состояния app.js ----------
  function activeParts() {
    const view = typeof state !== "undefined" ? state.view : null;
    if (!view || view.state !== "anomaly") return new Set();
    // Отмечаются только узлы из вероятных причин: риски и проверки называют много узлов «на всякий случай».
    const claims = (view.assessment && view.assessment.claims) || [];
    const causes = claims.filter((c) => c.kind === "cause");
    const text = (causes.length ? causes : claims.filter((c) => c.kind === "check")).map((c) => c.text).join(" ");
    return new Set(PARTS.filter((p) => p.re.test(text)).map((p) => p.id));
  }

  const pct = (v) => (v === null || v === undefined ? "—" : `${Math.round(v * 100)} %`);
  const num = (v) => (v === null || v === undefined ? "—" : v.toFixed(2).replace(".", ","));

  let lastKey = "";
  function render() {
    const view = typeof state !== "undefined" ? state.view : null;
    const vehicle = typeof state !== "undefined" ? state.vehicle : null;
    const active = activeParts();
    const key = JSON.stringify([view && view.diagnostic.result_id, view && view.state, [...active],
      view && view.defect_request_id, view && view.ticket_id, typeof state !== "undefined" && state.request && state.request.request_id]);
    if (key === lastKey) return;
    lastKey = key;

    $("hero").replaceChildren(sideView(active));
    // Подпись: это общий вид, а не конкретный цилиндр; узлы, которых нет на виде, перечисляются словами.
    const hidden = PARTS.filter((p) => active.has(p.id) && !(SPOTS[p.id] || []).length).map((p) => p.name.toLowerCase());
    const note = "Общий вид дизельного двигателя (рядный, шесть цилиндров), а не ваш двигатель точь‑в‑точь." +
      (hidden.length ? ` На этом виде не показаны: ${hidden.join(", ")}.` : "");
    $("hero-note").textContent = note;
    $("nodes-note").textContent = note;
    $("topview").replaceChildren(topView(active));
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
    $("row-manual").textContent = citations.length ? `Мест в руководстве ${citations.length}, ${docs.length === 1 ? docs[0] : "документов " + docs.length}` : (view ? "Выдержек нет" : "");

    // Главное действие белым, остальные серым, как в образце.
    const lead = !view ? null : view.state === "anomaly" ? "order" : view.state === "normal" ? "ask" : "repeat";
    document.querySelectorAll(".quick-btn").forEach((b) => b.classList.toggle("lead", b.dataset.go === lead));

    $("nodes-value").textContent = d ? pct(d.anomaly_score) : "—";
    $("nodes-line").textContent = d
      ? `Насколько звук отличается от нормы. Модель уверена на ${pct(d.confidence)}`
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
  const SCREENS = { result: "scr-result", nodes: "scr-nodes", history: "scr-history", chat: "scr-ask", order: "scr-order", manual: "scr-result" };
  const PILL = { home: "home", nodes: "nodes", history: "history", chat: "ask" };
  const ALL = new URLSearchParams(location.search).get("view") === "all";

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
    $("hero").replaceChildren(sideView(new Set()));
    $("topview").replaceChildren(topView(new Set()));
    const targets = ["result-body", "order-body", "answers", "vehicle", "session"].map($).filter(Boolean);
    let busy = false;
    const schedule = () => { if (busy) return; busy = true; requestAnimationFrame(() => { busy = false; render(); }); };
    const observer = new MutationObserver(schedule);
    targets.forEach((t) => observer.observe(t, { childList: true, subtree: true }));
    if (ALL) document.body.classList.add("all");
    // Ссылка со страницы парка (?vehicle=…&session=…) открывает сразу заключение.
    const params = new URLSearchParams(location.search);
    if (!ALL && !location.hash && params.get("vehicle") && params.get("session")) history.replaceState(null, "", "#/result");
    window.addEventListener("hashchange", route);
    route();
    schedule();
  });
})();
