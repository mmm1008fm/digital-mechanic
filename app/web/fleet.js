"use strict";

// Сводка по парку: группы машин по последним проверкам, причина, история и переход к сеансу.

const $ = (id) => document.getElementById(id);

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

const GROUP_CSS = { quarantine: "badge-bad", attention: "badge-warn", no_data: "badge-muted", ready: "badge-ok" };
const STATE_TEXT = {
  normal: "без отклонений",
  anomaly: "отклонение",
  retry_recording: "нужна повторная запись",
  review_recording: "качество записи не подтверждено",
};
const state = { summary: null, group: null };

function when(value) {
  return value ? new Date(value).toLocaleString("ru-RU", { dateStyle: "short", timeStyle: "short" }) : null;
}

function percent(value) {
  return typeof value === "number" ? `${Math.round(value * 100)}%` : null;
}

function sessionLink(vehicleId, sessionId) {
  const params = new URLSearchParams({ vehicle: vehicleId, session: sessionId });
  return `./?${params}`;
}

function describeCheck(check) {
  const parts = [STATE_TEXT[check.state] || check.state || "результат не получен"];
  if (check.anomaly_title) parts.push(check.anomaly_title);
  else if (check.anomaly_code) parts.push(`код ${check.anomaly_code}`);
  if (check.state === "anomaly" && percent(check.anomaly_score)) parts.push(`оценка ${percent(check.anomaly_score)}`);
  if (check.error) parts.push(check.error);
  return parts.join(", ");
}

async function toggleHistory(item, button, box) {
  if (!box.hidden) {
    box.hidden = true;
    button.textContent = "История проверок";
    return;
  }
  box.hidden = false;
  button.textContent = "Скрыть историю";
  if (box.dataset.loaded) return;
  box.replaceChildren(el("p", { class: "hint" }, "Загружаем историю…"));
  try {
    const response = await fetch(`/api/vehicles/${encodeURIComponent(item.vehicle.vehicle_id)}/history`, { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`Ошибка сервера ${response.status}`);
    const body = await response.json();
    box.replaceChildren(el("ol", { class: "fleet-history" }, body.checks.map((check) =>
      el("li", {},
        el("a", { href: sessionLink(item.vehicle.vehicle_id, check.session_id), class: "page-link" }, check.label || check.session_id),
        when(check.checked_at) ? ` · ${when(check.checked_at)}` : "",
        ` · ${describeCheck(check)}`))));
    box.dataset.loaded = "1";
  } catch (error) {
    box.replaceChildren(el("p", { class: "quality-why" }, `Не удалось загрузить историю: ${error.message}`));
  }
}

function renderItem(item, groupTitle) {
  const vehicle = item.vehicle;
  const facts = [vehicle.engine_model, vehicle.garage_no ? `гаражный № ${vehicle.garage_no}` : null,
    [vehicle.make, vehicle.model].filter(Boolean).join(" ") || null].filter(Boolean).join(" · ");
  const latest = item.latest;
  const history = el("div", { class: "fleet-history-box", hidden: true });
  const button = el("button", { class: "button page-toggle", type: "button" }, "История проверок");
  button.addEventListener("click", () => toggleHistory(item, button, history));
  return el("li", { class: `quality-row fleet-${item.group}`, "data-vehicle": vehicle.vehicle_id, "data-group": item.group },
    el("div", { class: "quality-head" },
      el("span", { class: `badge ${GROUP_CSS[item.group] || "badge-muted"}` }, groupTitle),
      el("p", { class: "quality-question" }, vehicle.label || vehicle.vehicle_id),
      el("span", { class: "hint" }, facts)),
    el("p", { class: "fleet-reason" }, item.reason),
    latest
      ? el("p", { class: "hint" }, "Последняя проверка: ",
          el("a", { href: sessionLink(vehicle.vehicle_id, latest.session_id), class: "page-link" }, latest.label || latest.session_id),
          when(latest.checked_at) ? ` · ${when(latest.checked_at)}` : "", ` · ${describeCheck(latest)}`)
      : el("p", { class: "hint" }, "Проверок нет."),
    el("div", { class: "actions" },
      latest ? el("a", { class: "button primary", href: sessionLink(vehicle.vehicle_id, latest.session_id) }, "Открыть разбор") : null,
      button),
    history);
}

function render() {
  const summary = state.summary;
  const titles = Object.fromEntries(summary.groups.map((group) => [group.group, group.title]));
  $("fleet-tiles").replaceChildren(...summary.groups.map((group) =>
    el("button", {
      class: `tile fleet-tile ${state.group === group.group ? "tile-active" : ""}`, type: "button", "data-group": group.group,
      "aria-pressed": String(state.group === group.group),
      onclick: () => { state.group = state.group === group.group ? null : group.group; render(); },
    }, el("strong", {}, group.count), el("span", {}, group.title))));
  const items = summary.items.filter((item) => !state.group || item.group === state.group);
  $("fleet-title").textContent = state.group ? `${titles[state.group]}: ${items.length}` : `Все машины: ${items.length}`;
  $("fleet-items").replaceChildren(...(items.length
    ? items.map((item) => renderItem(item, titles[item.group] || item.group))
    : [el("li", { class: "hint" }, "В этой группе машин нет.")]));
  $("fleet-rules").replaceChildren(...summary.rules.map((rule) =>
    el("li", {}, el("span", { class: `badge ${GROUP_CSS[rule.group] || "badge-muted"}` }, titles[rule.group] || rule.group), " ", rule.description)));
  const need = summary.items.filter((item) => item.group === "quarantine" || item.group === "attention").length;
  $("fleet-status").textContent = summary.total ? (need ? `Внимания требуют ${need} из ${summary.total}. Нажмите на группу, чтобы отфильтровать.` : `Все ${summary.total} в порядке. Нажмите на группу, чтобы отфильтровать.`) : "В парке пока нет машин.";
}

async function load() {
  try {
    const response = await fetch("/api/fleet/summary", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`Ошибка сервера ${response.status}`);
    state.summary = await response.json();
    render();
  } catch (error) {
    $("fleet-status").textContent = `Не удалось загрузить сводку: ${error.message}`;
  }
}

document.addEventListener("DOMContentLoaded", load);
