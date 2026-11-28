"use strict";
// Графики результата диагностики: только реальные числа сервиса (anomaly_score, confidence и история проверок машины).
// Вероятностей по отдельным причинам и спектра записи сервис не отдаёт, поэтому их здесь нет и быть не должно.
(() => {
  const THRESHOLD = 0.5;
  const NS = "http://www.w3.org/2000/svg";
  const BLUE = "#1f4e79", GREY_BLUE = "#7a93ab", INK = "#111", MUTED = "#555", TRACK = "#e6ebf0";
  const NO_CAUSES = "Сервис диагностики не отдаёт вероятности по отдельным причинам и спектр записи, поэтому показаны его итоговые оценки.";

  const PAINT = new Set(["fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linejoin", "paint-order", "text-anchor", "font-size", "font-weight"]);
  const app = () => (typeof state !== "undefined" ? state : null);
  const isNum = (v) => typeof v === "number" && Number.isFinite(v);
  const clamp = (v) => Math.min(1, Math.max(0, v));
  const score = (v) => v.toFixed(2).replace(".", ",");
  const percent = (v) => `${Math.round(v * 100)} %`;
  const r1 = (v) => Number(v.toFixed(1));

  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    node.append(...children.filter((c) => c !== null && c !== undefined));
    return node;
  }
  function s(tag, attrs, text) {
    const node = document.createElementNS(NS, tag);
    // Оформление пишем в style: общие правила страницы для svg сильнее атрибутов и перекрасили бы график.
    const look = tag === "svg" ? {} : Object.assign({ fill: "none", stroke: "none" }, tag === "text" ? { "text-anchor": "start", "font-weight": 400 } : {});
    for (const [k, v] of Object.entries(attrs || {})) {
      if (tag !== "svg" && PAINT.has(k)) look[k] = v; else node.setAttribute(k, String(v));
    }
    for (const [k, v] of Object.entries(look)) node.style.setProperty(k, k === "font-size" || k === "stroke-width" ? `${v}px` : String(v));
    if (text !== undefined) node.textContent = text;
    return node;
  }
  const label = (x, y, text, extra) => s("text", Object.assign({ x: r1(x), y: r1(y), "font-size": 14, fill: MUTED }, extra || {}), text);

  // ---------- 1. Эта проверка: два столбика на итоговых оценках ----------
  function barsChart(W, anomaly, confidence) {
    const left = 2, right = W - 2, span = right - left;
    const rows = [];
    let y = 0;
    const chart = s("svg", { viewBox: `0 0 ${W} 10`, role: "img", class: "charts-svg chart-bars", focusable: "false" });
    const said = [];

    if (isNum(anomaly)) {
      const side = anomaly >= THRESHOLD ? "выше границы нормы" : "ниже границы нормы";
      said.push(`Отличие звука от нормы ${score(anomaly)} по шкале от 0 до 1, ${side} ${score(THRESHOLD).replace(",50", ",5")}`);
      chart.append(label(left, y + 18, "Отличие звука от нормы", { "font-size": 16, fill: INK, "font-weight": 600 }));
      chart.append(label(right, y + 18, score(anomaly), { "font-size": 18, fill: INK, "font-weight": 700, "text-anchor": "end", class: "chart-value", "data-value": "anomaly" }));
      chart.append(s("rect", { x: left, y: y + 28, width: span, height: 22, rx: 4, fill: TRACK }));
      chart.append(s("rect", { x: left, y: y + 28, width: r1(Math.max(3, clamp(anomaly) * span)), height: 22, rx: 4, fill: BLUE, class: "chart-bar chart-bar-main" }));
      const tx = left + THRESHOLD * span;
      // Белая подложка, чтобы отметка читалась и поверх тёмного столбика.
      chart.append(s("line", { x1: r1(tx), x2: r1(tx), y1: y + 23, y2: y + 56, stroke: "#fff", "stroke-width": 5 }));
      chart.append(s("line", { x1: r1(tx), x2: r1(tx), y1: y + 23, y2: y + 56, stroke: MUTED, "stroke-width": 2, "stroke-dasharray": "4 3", class: "chart-limit" }));
      chart.append(label(left, y + 73, "0"));
      chart.append(label(tx, y + 73, "0,5 граница нормы", { "text-anchor": "middle" }));
      chart.append(label(right, y + 73, "1", { "text-anchor": "end" }));
      y += 92;
    }
    if (isNum(confidence)) {
      said.push(`Уверенность модели ${percent(confidence)}`);
      chart.append(label(left, y + 18, "Уверенность модели", { "font-size": 16, fill: INK }));
      chart.append(label(right, y + 18, percent(confidence), { "font-size": 16, fill: INK, "font-weight": 600, "text-anchor": "end", class: "chart-value", "data-value": "confidence" }));
      chart.append(s("rect", { x: left, y: y + 28, width: span, height: 14, rx: 4, fill: TRACK }));
      chart.append(s("rect", { x: left, y: y + 28, width: r1(Math.max(3, clamp(confidence) * span)), height: 14, rx: 4, fill: GREY_BLUE, class: "chart-bar" }));
      chart.append(label(left, y + 61, "0 %"));
      chart.append(label(right, y + 61, "100 %", { "text-anchor": "end" }));
      y += 68;
    }
    rows.push(y);
    chart.setAttribute("viewBox", `0 0 ${W} ${y}`);
    chart.setAttribute("aria-label", `Оценки этой проверки. ${said.join(". ")}.`);
    return chart;
  }

  // ---------- 2. Проверки этой машины: линия отличия от нормы ----------
  function dateLabel(value) {
    const d = value ? new Date(value) : null;
    return d && !Number.isNaN(d.getTime()) ? d.toLocaleDateString("ru-RU", { day: "numeric", month: "short" }) : null;
  }

  function lineChart(W, checks, currentId) {
    const H = 232, left = 40, right = W - 16, top = 40, bottom = H - 34;
    const n = checks.length;
    const x = (i) => (n > 1 ? left + 10 + (i * (right - left - 20)) / (n - 1) : (left + right) / 2);
    const y = (v) => bottom - clamp(v) * (bottom - top);
    const chart = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", class: "charts-svg chart-line", focusable: "false" });

    chart.append(label(0, 15, "отличие звука от нормы, от 0 до 1"));
    for (const [value, text] of [[0, "0"], [THRESHOLD, "0,5"], [1, "1"]]) {
      chart.append(label(left - 8, y(value) + 5, text, { "text-anchor": "end" }));
      if (value !== THRESHOLD) chart.append(s("line", { x1: left, x2: right, y1: r1(y(value)), y2: r1(y(value)), stroke: value ? "#d5dbe1" : "#8a949e", "stroke-width": 1 }));
    }
    chart.append(s("line", { x1: left, x2: right, y1: r1(y(THRESHOLD)), y2: r1(y(THRESHOLD)), stroke: MUTED, "stroke-width": 2, "stroke-dasharray": "5 4", class: "chart-limit" }));

    const scored = checks.map((c, i) => ({ c, i })).filter((p) => isNum(p.c.anomaly_score));
    if (scored.length > 1) {
      chart.append(s("path", { d: scored.map((p, k) => `${k ? "L" : "M"}${r1(x(p.i))} ${r1(y(p.c.anomaly_score))}`).join(" "),
        fill: "none", stroke: BLUE, "stroke-width": 2.5, "stroke-linejoin": "round", class: "chart-path" }));
    }
    let currentAt = -1;
    checks.forEach((c, i) => {
      const has = isNum(c.anomaly_score);
      const cx = r1(x(i)), cy = r1(has ? y(c.anomaly_score) : bottom);
      if (c.session_id === currentId) {
        currentAt = i;
        chart.append(s("circle", { cx, cy, r: 10, fill: "#fff", stroke: INK, "stroke-width": 2.5, class: "chart-current" }));
      }
      chart.append(has
        ? s("circle", { cx, cy, r: 5.5, fill: BLUE, class: "chart-dot" })
        : s("circle", { cx, cy, r: 5.5, fill: "#fff", stroke: BLUE, "stroke-width": 2, class: "chart-gap" }));
    });

    // Подпись границы ставим с той стороны, где нет текущей точки.
    const currentRight = currentAt >= 0 && x(currentAt) > (left + right) / 2;
    chart.append(label(currentRight ? left + 6 : right - 2, y(THRESHOLD) - 7, "граница нормы", { "text-anchor": currentRight ? "start" : "end", class: "chart-limit-label" }));

    if (currentAt >= 0) {
      const c = checks[currentAt];
      const has = isNum(c.anomaly_score);
      const cx = x(currentAt), cy = has ? y(c.anomaly_score) : bottom;
      const anchor = cx < left + 60 ? "start" : cx > right - 60 ? "end" : "middle";
      const tx = anchor === "start" ? cx - 10 : anchor === "end" ? cx + 10 : cx;
      chart.append(label(tx, cy - 17, has ? `эта проверка ${score(c.anomaly_score)}` : "эта проверка без оценки",
        { "font-size": 16, fill: INK, "font-weight": 700, "text-anchor": anchor, class: "chart-current-label",
          stroke: "#fff", "stroke-width": 4, "paint-order": "stroke", "stroke-linejoin": "round" }));
    }

    const first = dateLabel(checks[0].checked_at), last = dateLabel(checks[n - 1].checked_at);
    const dated = Boolean(first && last);
    chart.append(label(left, H - 6, dated ? first : "проверка 1", { class: "chart-x-first" }));
    if (n > 1) chart.append(label(right, H - 6, dated ? last : `проверка ${n}`, { "text-anchor": "end", class: "chart-x-last" }));

    const said = checks.map((c, i) => `проверка ${i + 1}${dateLabel(c.checked_at) ? " " + dateLabel(c.checked_at) : ""} ${isNum(c.anomaly_score) ? score(c.anomaly_score) : "без оценки"}`);
    chart.setAttribute("aria-label", `Отличие звука от нормы по проверкам машины, шкала от 0 до 1, граница нормы 0,5. ${said.join("; ")}.`
      + (currentAt >= 0 ? ` Выбрана проверка ${currentAt + 1}.` : ""));
    return chart;
  }

  // ---------- История машины: свой запрос той же ссылкой, что у панели, кэш по машине ----------
  const cache = new Map();
  function history(vehicleId, stamp) {
    const key = `${vehicleId}|${stamp}`;
    if (!cache.has(key)) {
      const request = fetch(`/api/vehicles/${encodeURIComponent(vehicleId)}/history`)
        .then((r) => (r.ok ? r.json() : null))
        .then((body) => (body && Array.isArray(body.checks) ? body.checks : null))
        .catch(() => null);
      cache.set(key, request);
      request.then((checks) => { if (!checks && cache.get(key) === request) cache.delete(key); });
    }
    return cache.get(key);
  }
  function ordered(checks) {
    if (!checks.every((c) => dateLabel(c.checked_at))) return checks;
    return checks.slice().sort((a, b) => new Date(a.checked_at) - new Date(b.checked_at));
  }

  // ---------- Блок на экране заключения ----------
  let root = null, nowBox = null, pastBox = null;
  function mount() {
    if (root && root.isConnected) return true;
    const body = document.getElementById("result-body");
    if (!body || !body.parentNode) return false;
    nowBox = h("div", { class: "chart-area", id: "chart-now" });
    pastBox = h("div", { class: "chart-area", id: "chart-past" });
    root = h("section", { class: "charts", id: "charts", "aria-label": "Графики результата диагностики" },
      h("div", { class: "chart-card" }, h("h3", { class: "chart-title" }, "Эта проверка"), nowBox,
        h("p", { class: "chart-note", id: "chart-no-causes" }, NO_CAUSES)),
      h("div", { class: "chart-card" }, h("h3", { class: "chart-title" }, "Проверки этой машины"), pastBox));
    root.hidden = true;
    body.parentNode.insertBefore(root, body);
    return true;
  }

  const width = (box) => Math.round(Math.min(720, Math.max(280, box.clientWidth || 328)));

  let drawnKey = "";
  let pastChecks = null, pastFor = "";
  function render() {
    if (!mount()) return;
    const st = app();
    const view = st ? st.view : null;
    const d = view && view.diagnostic;
    if (!d) { if (!root.hidden) root.hidden = true; drawnKey = ""; return; }
    if (root.hidden) root.hidden = false;
    const vehicleId = d.vehicle_id || (st.vehicle && st.vehicle.vehicle_id) || "";
    const stamp = Array.isArray(st.sessions) ? st.sessions.length : 0;
    const histKey = `${vehicleId}|${stamp}`;
    if (pastFor !== histKey) {
      pastFor = histKey;
      pastChecks = null;
      if (vehicleId) history(vehicleId, stamp).then((checks) => { if (pastFor === histKey) { pastChecks = checks ? ordered(checks) : false; schedule(); } });
    }
    const key = JSON.stringify([d.result_id, d.session_id, view.state, d.anomaly_score, d.confidence, width(nowBox), width(pastBox),
      histKey, pastChecks === null ? "wait" : pastChecks === false ? "none" : pastChecks.length]);
    if (key === drawnKey) return;
    drawnKey = key;

    // 1. Эта проверка.
    const failed = view.state === "retry_recording" || (!isNum(d.anomaly_score) && !isNum(d.confidence));
    if (failed) {
      nowBox.replaceChildren(h("p", { class: "chart-empty", id: "chart-no-scores" },
        view.state === "review_recording" ? "Оценок нет: качество записи не подтверждено" : "Оценок нет: запись не принята"));
    } else {
      const parts = [barsChart(width(nowBox), d.anomaly_score, d.confidence)];
      if (view.state === "review_recording") parts.push(h("p", { class: "chart-note" }, "Качество записи не подтверждено, оценки предварительные."));
      nowBox.replaceChildren(...parts);
    }

    // 2. Проверки этой машины.
    if (pastChecks === null) {
      pastBox.replaceChildren(h("p", { class: "chart-note" }, "Загружаем проверки машины…"));
    } else if (!pastChecks || !pastChecks.length) {
      pastBox.replaceChildren(h("p", { class: "chart-empty" }, "История проверок этой машины недоступна"));
    } else {
      const scored = pastChecks.filter((c) => isNum(c.anomaly_score)).length;
      const legend = h("p", { class: "chart-legend" },
        h("span", { class: "chart-key" }, h("i", { class: "key-dot" }), `с оценкой: ${scored}`),
        h("span", { class: "chart-key" }, h("i", { class: "key-gap" }), `без оценки: ${pastChecks.length - scored}`),
        h("span", { class: "chart-key" }, h("i", { class: "key-current" }), "эта проверка"),
        h("span", { class: "chart-key" }, h("i", { class: "key-limit" }), "граница нормы 0,5"));
      pastBox.replaceChildren(lineChart(width(pastBox), pastChecks, d.session_id || st.sessionId), legend);
    }
  }

  let queued = false;
  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; try { render(); } catch (error) { console.error("charts", error); } });
  }

  function start() {
    // Наблюдаем только чужие узлы; свой блок лежит рядом с #result-body, а не внутри него.
    const observer = new MutationObserver(schedule);
    for (const id of ["result-body", "vehicle", "session"]) {
      const node = document.getElementById(id);
      if (node) observer.observe(node, { childList: true });
    }
    for (const id of ["vehicle", "session"]) {
      const node = document.getElementById(id);
      if (node) node.addEventListener("change", schedule);
    }
    window.addEventListener("resize", schedule);
    window.addEventListener("hashchange", schedule);
    schedule();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
