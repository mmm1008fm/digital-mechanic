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

  // ---------- Двигатель сбоку: главный экран ----------
  const CYL = [96, 152, 208, 264];
  function sideView(active) {
    const part = (id, ...kids) => svg("g", { "data-part": id, class: active.has(id) ? "on" : "off" }, ...kids);
    const root = svg("svg", { viewBox: "0 0 360 210", class: "engine side", role: "img",
      "aria-label": "Двигатель сбоку" + (active.size ? `. Отмечено: ${names(active)}` : "") },
      // ремень и шкивы спереди, всегда спокойным контуром
      svg("g", { class: "base" },
        svg("circle", { cx: 40, cy: 150, r: 20 }), svg("circle", { cx: 40, cy: 150, r: 7 }),
        svg("circle", { cx: 46, cy: 58, r: 14 }), svg("circle", { cx: 26, cy: 104, r: 9 }),
        svg("path", { d: "M33 47 L17 102 L22 140 M59 62 L60 150" }),
        svg("rect", { x: 316, y: 92, width: 20, height: 92, rx: 4 }),
        svg("rect", { x: 70, y: 96, width: 246, height: 66, rx: 6, class: "block" }),
        svg("path", { d: "M96 34 h168 M110 26 h140" , class: "thin" })),
      part("pan", svg("path", { d: "M82 162 H304 L292 192 Q289 198 281 198 H105 Q97 198 94 192 Z" })),
      part("pistons", ...CYL.map((x) => svg("rect", { x: x - 18, y: 104, width: 36, height: 26, rx: 3 })),
        ...CYL.map((x) => svg("path", { d: `M${x} 130 V146` }))),
      part("crank", svg("path", { d: "M84 148 H302" }), ...CYL.map((x) => svg("circle", { cx: x, cy: 148, r: 5 }))),
      part("head", svg("rect", { x: 74, y: 66, width: 238, height: 30, rx: 4 })),
      part("valves", ...CYL.flatMap((x) => [x - 9, x + 9].map((v) => svg("path", { d: `M${v} 70 V90 M${v - 5} 90 H${v + 5}` })))),
      part("cam", svg("path", { d: "M80 66 V50 Q80 38 92 38 H294 Q306 38 306 50 V66 Z" }),
        svg("path", { d: "M92 52 H294" }), ...CYL.map((x) => svg("circle", { cx: x, cy: 52, r: 4 }))),
    );
    const marks = { valves: [152, 80], head: [236, 81], cam: [180, 52], pistons: [208, 117], crank: [124, 148], pan: [194, 180] };
    active.forEach((id) => root.append(dot(...marks[id])));
    return root;
  }

  function dot(x, y) {
    return svg("g", { class: "mark" }, svg("circle", { cx: x, cy: y, r: 11, class: "halo" }), svg("circle", { cx: x, cy: y, r: 5 }));
  }

  // ---------- Двигатель сверху: экран узлов ----------
  const ROWS = [112, 174, 236, 298];
  function topView(active) {
    const part = (id, ...kids) => svg("g", { "data-part": id, class: active.has(id) ? "on" : "off" }, ...kids);
    const root = svg("svg", { viewBox: "0 0 240 400", class: "engine top", role: "img",
      "aria-label": "Двигатель сверху" + (active.size ? `. Отмечено: ${names(active)}` : "") },
      part("pan", svg("rect", { x: 36, y: 56, width: 168, height: 300, rx: 22, class: "dashed" })),
      svg("g", { class: "base" },
        svg("rect", { x: 70, y: 18, width: 100, height: 34, rx: 17 }),
        svg("circle", { cx: 98, cy: 35, r: 11 }), svg("circle", { cx: 142, cy: 35, r: 11 }),
        svg("rect", { x: 72, y: 356, width: 96, height: 22, rx: 11 })),
      part("head", svg("rect", { x: 56, y: 64, width: 128, height: 284, rx: 14 })),
      part("cam", ...[88, 152].map((x) => svg("path", { d: `M${x} 78 V334` })),
        ...ROWS.flatMap((y) => [88, 152].map((x) => svg("ellipse", { cx: x, cy: y, rx: 6, ry: 9 })))),
      part("pistons", ...ROWS.map((y) => svg("circle", { cx: 120, cy: y, r: 22 }))),
      part("valves", ...ROWS.flatMap((y) => [[-9, -9], [9, -9], [-9, 9], [9, 9]].map(([dx, dy]) =>
        svg("circle", { cx: 120 + dx, cy: y + dy, r: 4 })))),
      part("crank", svg("path", { d: "M120 64 V356", class: "dashed" })),
    );
    // Отметка неисправного узла: звуковая волна, диагноз ведь акустический.
    const spots = { valves: [[120, 112], [120, 174]], head: [[70, 205]], cam: [[152, 236]], pistons: [[120, 236]], crank: [[120, 330]], pan: [[46, 300]] };
    active.forEach((id) => spots[id].forEach(([x, y]) => root.append(wave(x, y))));
    return root;
  }

  function wave(x, y) {
    const d = [-7, 0, 7].map((dx) => `M${x + dx} ${y - 9} q4 4.5 0 9 q-4 4.5 0 9`).join(" ");
    return svg("path", { d, class: "wave" });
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
    $("topview").replaceChildren(topView(active));
    $("home-model").textContent = vehicle ? vehicle.engine_model : "";
    $("home-model-sub").textContent = vehicle
      ? [vehicle.make, vehicle.model].filter(Boolean).join(" ") || "Учебный двигатель стенда"
      : "";

    const meta = view && typeof STATES !== "undefined" ? STATES[view.state] : null;
    const d = view && view.diagnostic;
    $("row-result").textContent = meta
      ? (view.state === "anomaly" ? `Отклонение · уверенность ${pct(d.confidence)}` : meta.title)
      : "Выберите сеанс";
    $("row-nodes").textContent = active.size ? names(active) : (view ? "Отметок нет" : "");
    $("row-ask").textContent = view ? "Вопросы по руководству" : "";
    $("row-order").textContent = orderLine(view);
    const citations = view && view.assessment ? view.assessment.citations || [] : [];
    const docs = [...new Set(citations.map((c) => c.document_id))];
    $("row-manual").textContent = citations.length ? `Выдержек ${citations.length} · ${docs.length === 1 ? docs[0] : "документов " + docs.length}` : (view ? "Выдержек нет" : "");

    // Главное действие белым, остальные серым, как в образце.
    const lead = !view ? null : view.state === "anomaly" ? "order" : view.state === "normal" ? "ask" : "repeat";
    document.querySelectorAll(".quick-btn").forEach((b) => b.classList.toggle("lead", b.dataset.go === lead));

    $("nodes-value").textContent = d ? pct(d.anomaly_score) : "—";
    $("nodes-line").textContent = d
      ? `Индекс отклонения · уверенность ${pct(d.confidence)}`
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
    if (view.can_preview) return "Не создана";
    return "Недоступна для этого сеанса";
  }

  // ---------- История проверок ----------
  let historyFor = null;
  async function loadHistory() {
    const vehicle = typeof state !== "undefined" ? state.vehicle : null;
    if (!vehicle || window.CONTRACT_DEMO) { $("scr-history").hidden = !vehicle; if (!vehicle) return; }
    const sessionId = typeof state !== "undefined" ? state.sessionId : null;
    const key = vehicle.vehicle_id + "|" + sessionId;
    if (historyFor === key) return;
    historyFor = key;
    try {
      const response = await fetch(`/api/vehicles/${encodeURIComponent(vehicle.vehicle_id)}/history`);
      if (!response.ok) throw new Error(String(response.status));
      const body = await response.json();
      if (historyFor !== key) return;
      drawHistory(body.checks || [], sessionId);
      $("scr-history").hidden = false;
    } catch {
      $("scr-history").hidden = true;
    }
  }

  function drawHistory(checks, current) {
    const scored = checks.filter((c) => typeof c.anomaly_score === "number");
    const now = scored.find((c) => c.session_id === current) || scored[scored.length - 1];
    $("hist-value").textContent = now ? num(now.anomaly_score) : "—";
    $("hist-unit").textContent = now ? ` из 1 · ${now.label}` : "";
    const W = 360, H = 220, padX = 24, top = 20, bottom = 186;
    const x = (i) => padX + (scored.length < 2 ? (W - 2 * padX) / 2 : (i * (W - 2 * padX)) / (scored.length - 1));
    const y = (v) => bottom - v * (bottom - top);
    const chart = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart-svg", role: "img",
      "aria-label": "Индекс отклонения по сеансам: " + scored.map((c) => `${c.label} ${num(c.anomaly_score)}`).join(", ") });
    [0, 0.5, 1].forEach((v) => chart.append(svg("path", { d: `M0 ${y(v)} H${W}`, class: v === 0 ? "axis" : "grid" })));
    scored.forEach((c, i) => chart.append(svg("path", { d: `M${x(i)} ${top} V${bottom}`, class: "grid v" })));
    const threshold = 0.5;
    chart.append(svg("path", { d: `M0 ${y(threshold)} H${W}`, class: "threshold" }));
    const t = svg("text", { x: W - 4, y: y(threshold) - 6, class: "tick end" });
    t.textContent = "порог 0,5";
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
