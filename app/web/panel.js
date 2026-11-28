"use strict";
// Панель единого экрана: крупный статус, мини-график истории, одна кнопка по исходу проверки.
// Только читает `state` из app.js и готовые строки car.js; работает лишь при классе `uni` у body.
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const $ = (id) => document.getElementById(id);
  const isUni = () => document.body.classList.contains("uni");
  const pct = (v) => (typeof v === "number" ? `${Math.round(v * 100)} %` : "—");
  const num = (v) => (typeof v === "number" ? v.toFixed(2).replace(".", ",") : "—");
  // Граница нормы та же, что на большом графике истории в car.js.
  const THRESHOLD = 0.5;
  const WORDS = { normal: "Норма", anomaly: "Отклонение", retry_recording: "Сбой записи", review_recording: "Качество неизвестно" };

  const el = (tag, attrs, text) => {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => node.setAttribute(k, v));
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const svg = (tag, attrs) => {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
    return node;
  };
  const app = () => (typeof state !== "undefined" ? state : null);
  // Человеческий заголовок отклонения; служебные коды вида DEMO_… механику не показываем.
  const humanTitle = (text) => (typeof text === "string" && text.trim() && !/[A-Z]{2,}_[A-Z0-9_]+/.test(text) ? text.trim().replace(/[.\s]+$/, "") : "");

  // ---------- Крупный статус ----------
  function renderStatus(view) {
    const box = $("uni-status");
    if (!view) { box.removeAttribute("data-state"); box.replaceChildren(); return ""; }
    const meta = typeof STATES !== "undefined" ? STATES[view.state] || STATES.review_recording : null;
    const kind = meta ? meta.css.replace("status-", "") : "review";
    const d = view.diagnostic || {};
    let line;
    if (view.state === "normal" || view.state === "anomaly") {
      line = `Отличие звука от нормы ${num(d.anomaly_score)} из 1. Модель уверена на ${pct(d.confidence)}.`;
      const title = view.state === "anomaly" ? humanTitle(d.anomaly_title || (view.verdict && view.verdict.anomaly_title)) : "";
      if (title) line = `${title}. ${line}`;
      // Запись принята с помехами (signal_quality=warning): говорим об этом рядом со статусом.
      if (d.audio_quality && d.audio_quality.reason_code) line += " Запись с помехами, уверенность снижена.";
    } else if (view.state === "retry_recording") {
      line = "Вывода о двигателе нет. Запишите звук заново.";
    } else {
      line = "Вывода о двигателе нет.";
    }
    box.dataset.state = kind;
    const word = el("p", { class: "uni-status-word" });
    word.append(el("span", { class: "uni-status-dot", "aria-hidden": "true" }), WORDS[view.state] || WORDS.review_recording);
    box.replaceChildren(word, el("p", { class: "uni-status-line" }, line));
    return kind;
  }

  // ---------- Одна кнопка по исходу ----------
  function renderAction(view) {
    const box = $("uni-action");
    const s = app();
    let button = null;
    if (view && view.state === "anomaly") {
      const done = Boolean(view.ticket_id || view.defect_request_id || (s && s.request));
      button = el("a", { class: "button primary", href: "#/order" }, done ? "Открыть заявку" : "Создать заявку");
    } else if (view && view.state !== "normal") {
      button = el("a", { class: "button", href: "#/result" }, "Как повторить запись");
    }
    if (button) box.replaceChildren(button); else box.replaceChildren();
  }

  // ---------- История: свой запрос той же ссылкой, кэш по машине ----------
  const cache = new Map();
  function history(vehicleId) {
    if (!cache.has(vehicleId)) {
      const request = fetch(`/api/vehicles/${encodeURIComponent(vehicleId)}/history`)
        .then((r) => (r.ok ? r.json() : null))
        .then((body) => (body && Array.isArray(body.checks) ? body.checks : null))
        .catch(() => null);
      cache.set(vehicleId, request);
      // Неудачу не запоминаем: следующая отрисовка попробует снова.
      request.then((checks) => { if (!checks && cache.get(vehicleId) === request) cache.delete(vehicleId); });
    }
    return cache.get(vehicleId);
  }

  function spark(checks, current) {
    const scored = checks.filter((c) => typeof c.anomaly_score === "number");
    if (scored.length < 2) return null;
    const W = 96, H = 28, pad = 4;
    const x = (i) => pad + (i * (W - 2 * pad)) / (scored.length - 1);
    const y = (v) => H - pad - Math.min(1, Math.max(0, v)) * (H - 2 * pad);
    const f = (v) => Number(v.toFixed(1));
    const chart = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, class: "uni-spark-svg", focusable: "false" });
    chart.append(svg("path", { d: `M0 ${f(y(THRESHOLD))} H${W}`, class: "uni-spark-limit" }));
    chart.append(svg("path", { d: scored.map((c, i) => `${i ? "L" : "M"}${f(x(i))} ${f(y(c.anomaly_score))}`).join(" "), class: "uni-spark-line" }));
    const at = scored.findIndex((c) => c.session_id === current);
    if (at >= 0) chart.append(svg("circle", { cx: f(x(at)), cy: f(y(scored[at].anomaly_score)), r: 3, class: "uni-spark-dot" }));
    return chart;
  }

  let historyKey = "";
  function renderHistory() {
    const s = app();
    const vehicleId = s && s.vehicle ? s.vehicle.vehicle_id : null;
    const sessionId = s ? s.sessionId : null;
    const key = `${vehicleId}|${sessionId}`;
    if (key === historyKey) return;
    historyKey = key;
    if (!vehicleId) { $("uni-history").textContent = ""; $("uni-spark").replaceChildren(); return; }
    history(vehicleId).then((checks) => {
      if (historyKey !== key) return;
      if (!checks) { historyKey = ""; $("uni-history").textContent = ""; $("uni-spark").replaceChildren(); return; }
      const scored = checks.filter((c) => typeof c.anomaly_score === "number").length;
      $("uni-history").textContent = checks.length ? `Проверок ${checks.length}, с оценкой ${scored}` : "Проверок пока нет";
      const chart = spark(checks, sessionId);
      if (chart) $("uni-spark").replaceChildren(chart); else $("uni-spark").replaceChildren();
    });
  }

  // ---------- Общая отрисовка ----------
  const setText = (node, text) => { if (node.textContent !== text) node.textContent = text; };
  let statusKey = null;
  function render() {
    if (!isUni()) return;
    const s = app();
    const view = s ? s.view : null;
    const key = JSON.stringify([view && view.diagnostic && view.diagnostic.result_id, view && view.state,
      view && view.defect_request_id, view && view.ticket_id, Boolean(s && s.request && s.request.request_id), Boolean(s && s.request)]);
    if (key !== statusKey) {
      statusKey = key;
      renderStatus(view);
      renderAction(view);
    }
    // Строки узлов и руководства повторяют готовый текст car.js.
    const nodes = ($("row-nodes") || {}).textContent || "";
    setText($("uni-nodes"), view ? (nodes && nodes !== "Ничего не отмечено" ? nodes : "Схема двигателя и объёмный вид") : "");
    setText($("uni-manual"), view ? (($("row-manual") || {}).textContent || "") : "");
    renderHistory();
  }

  function start() {
    if (!isUni() || !$("uni-status") || !$("uni-action")) return;
    let busy = false;
    const schedule = () => { if (busy) return; busy = true; requestAnimationFrame(() => { busy = false; render(); }); };
    const observer = new MutationObserver(schedule);
    // Свои элементы (uni-*) не наблюдаются, поэтому отрисовка не зацикливается.
    ["result-body", "order-body", "vehicle", "session", "row-nodes", "row-manual", "row-order"].map($).filter(Boolean)
      .forEach((t) => observer.observe(t, { childList: true, subtree: true, characterData: true }));
    ["vehicle", "session"].map($).filter(Boolean).forEach((t) => t.addEventListener("change", schedule));
    schedule();
  }

  // Класс uni ставит car.js в своём DOMContentLoaded; этот файл подключён позже, его обработчик идёт следом.
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
