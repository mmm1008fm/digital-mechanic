"use strict";

// Страница качества: живой прогон эталона на сервере и разбор каждого вопроса.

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

const OUTCOME = { answer: "Ответ", clarify: "Уточнение", abstain: "Отказ" };
const OUTCOME_CSS = { answer: "badge-ok", clarify: "badge-warn", abstain: "badge-muted" };
const GROUPS = {
  norm: "норматив",
  procedure: "процедура",
  signal: "сигнал диагностики",
  clarify: "нужно уточнение",
  unsupported: "нет в руководстве",
};
const TILES = [
  ["answer", "Ответ там, где он есть в руководстве"],
  ["clarify", "Уточнение там, где вопрос неоднозначен"],
  ["abstain", "Отказ там, где источника нет"],
  ["evidence_complete", "Ответ со всеми нужными страницами"],
  ["norm", "Норматив с числом, единицей и условием"],
  ["critical", "Критические ошибки"],
];

function tile(key, label, share) {
  // Для критических ошибок хорошо ноль, для остального — совпадение числителя со знаменателем.
  const good = key === "critical" ? share.n === 0 : share.n === share.of;
  return el("div", { class: `tile ${good ? "tile-good" : "tile-miss"}`, "data-tile": key },
    el("strong", {}, `${share.n} из ${share.of}`), el("span", {}, label));
}

function pageLinks(pages) {
  if (!pages.length) return el("span", { class: "hint" }, "—");
  return el("span", {}, pages.map((page, index) => [
    index ? ", " : "",
    el("a", { href: page.url, target: "_blank", rel: "noopener", class: "page-link" },
      `${page.document_id}, стр. ${page.pdf_page}`),
  ]));
}

function why(row) {
  const reasons = [];
  if (!row.disposition_ok) reasons.push(`ожидалось «${OUTCOME[row.expected]}», получено «${OUTCOME[row.got]}»`);
  if (row.evidence_complete === false && row.disposition_ok) reasons.push("в ответе не все нужные страницы");
  if (row.norm_ok === false && row.disposition_ok) reasons.push("норматив без числа, единицы или условия");
  for (const item of row.critical) reasons.push(`критическая ошибка: ${item}`);
  return reasons.join("; ");
}

function renderRow(row) {
  return el("li", { class: `quality-row ${row.ok ? "row-ok" : "row-miss"}`, "data-case": row.case_id, "data-ok": String(row.ok) },
    el("div", { class: "quality-head" },
      el("span", { class: "quality-mark", "aria-hidden": "true" }, row.ok ? "✓" : "×"),
      el("p", { class: "quality-question" }, row.question),
      el("span", { class: "hint" }, `${row.case_id} · ${GROUPS[row.group] || row.group} · ${row.engine_model}`)),
    el("div", { class: "quality-outcome" },
      el("span", { class: "hint" }, "ожидалось "), el("span", { class: `badge ${OUTCOME_CSS[row.expected]}` }, OUTCOME[row.expected]),
      el("span", { class: "hint" }, " получено "), el("span", { class: `badge ${OUTCOME_CSS[row.got]}` }, OUTCOME[row.got])),
    row.ok ? null : el("p", { class: "quality-why" }, why(row)),
    row.claims.length
      ? el("ul", { class: "quality-claims" }, row.claims.map((text) => el("li", {}, text)))
      : el("p", { class: "hint" }, row.message),
    el("p", { class: "hint" }, "Страницы в ответе: ", pageLinks(row.cited_pages),
      row.expected_pages.length ? [" · по эталону: ", pageLinks(row.expected_pages)] : null),
  );
}

function renderSplit(part) {
  const sorted = [...part.rows].sort((a, b) => Number(a.ok) - Number(b.ok));
  const misses = sorted.filter((row) => !row.ok);
  const goods = sorted.filter((row) => row.ok);
  const total = part.rows.length;
  return el("section", { class: "panel", "data-split": part.split },
    el("h2", {}, part.title),
    el("p", { class: `page-verdict ${misses.length ? "verdict-miss" : "verdict-ok"}` },
      el("strong", {}, `${goods.length} из ${total}`), misses.length ? ` верно, промахов ${misses.length}` : " верно, промахов нет"),
    misses.length ? el("ul", { class: "quality-rows" }, misses.map(renderRow)) : null,
    goods.length
      ? el("details", { class: "page-fold" }, el("summary", {}, `Верные ответы (${goods.length})`),
          el("ul", { class: "quality-rows" }, goods.map(renderRow)))
      : null,
    el("details", { class: "page-fold" }, el("summary", {}, "Показатели по видам"),
      el("div", { class: "tiles" }, TILES.map(([key, label]) => tile(key, label, part.summary[key])))),
    part.skipped_no_vehicle.length
      ? el("p", { class: "hint" }, `Не прогонялись (вопрос без выбранной машины): ${part.skipped_no_vehicle.map((item) => item.case_id).join(", ")}.`)
      : null,
  );
}

async function run() {
  const button = $("quality-run");
  button.disabled = true;
  $("quality-status").textContent = "Прогоняем эталон на сервере…";
  try {
    const response = await fetch("/api/quality/run", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`Ошибка сервера ${response.status}`);
    const body = await response.json();
    if (!body.available) {
      $("quality-scope").textContent = "";
      $("quality-body").replaceChildren(el("section", { class: "panel" }, el("p", {}, body.reason)));
      $("quality-status").textContent = "";
      return;
    }
    $("quality-scope").textContent = `${body.scope} Отвечает: ${body.answerer.toLowerCase()}.`;
    $("quality-body").replaceChildren(...body.splits.map(renderSplit));
    $("quality-status").textContent = `Прогон выполнен в ${new Date().toLocaleTimeString("ru-RU")}.`;
  } catch (error) {
    $("quality-status").textContent = `Не удалось прогнать эталон: ${error.message}`;
  } finally {
    button.disabled = false;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  $("quality-run").addEventListener("click", run);
  run();
});
