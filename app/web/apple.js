"use strict";

// Один экран с чатом. Подробности по требованию — в боковой панели: двигатель с обведённым узлом
// и страница руководства с подсвеченной цитатой. Логика заключения, вопросов и заявки — в app.js.
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const $ = (id) => document.getElementById(id);
  const svg = (tag, attrs = {}) => {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
    return node;
  };

  // Разрез двигателя (Wikimedia Commons, CC BY-SA 3.0, см. docs/credits.md), координаты в пикселях 329×558.
  const IMG = { src: "img/engine-cutaway.png", w: 329, h: 558 };
  const PARTS = [
    { id: "valves", name: "клапаны", re: /клапан|зазор|толкател/i, box: [96, 112, 140, 48] },
    { id: "head", name: "головка блока", re: /головк|гбц/i, box: [22, 52, 288, 120] },
    { id: "cam", name: "распредвал", re: /распредел|распредвал/i, box: [50, 4, 232, 62] },
    { id: "pistons", name: "поршень", re: /поршн|компресси/i, box: [104, 168, 124, 104] },
    { id: "crank", name: "коленвал", re: /коленчат|коленвал|шатун/i, box: [116, 400, 112, 150] },
    { id: "pan", name: "картер", re: /поддон|уровень масла|давление масла/i, box: [8, 470, 314, 84] },
  ];

  function activeParts() {
    const view = typeof state !== "undefined" ? state.view : null;
    if (!view || view.state !== "anomaly") return [];
    const claims = (view.assessment && view.assessment.claims) || [];
    const causes = claims.filter((c) => c.kind === "cause");
    const text = (causes.length ? causes : claims.filter((c) => c.kind === "check")).map((c) => c.text).join(" ");
    return PARTS.filter((p) => p.re.test(text));
  }

  function renderEngine() {
    const active = activeParts();
    const img = document.createElement("img");
    img.src = IMG.src; img.alt = ""; img.width = IMG.w; img.height = IMG.h;
    const overlay = svg("svg", { viewBox: `0 0 ${IMG.w} ${IMG.h}`, role: "img",
      "aria-label": "Разрез двигателя" + (active.length ? `. Обведено: ${active.map((p) => p.name).join(", ")}` : "") });
    // Узел выделен тонкой чёрной рамкой, без цвета. Несколько узлов — несколько рамок.
    active.forEach((p) => {
      const [x, y, w, h] = p.box;
      overlay.append(svg("rect", { x, y, width: w, height: h, rx: 10, class: "frame" }));
    });
    $("drawer-engine").replaceChildren(img, overlay);
    $("drawer-parts").textContent = active.length
      ? `Обведено по вероятным причинам из заключения: ${active.map((p) => p.name).join(", ")}.`
      : "Узлы в заключении не названы.";
  }

  let opener = null;
  function openPanel(from) {
    opener = from || document.activeElement;
    renderEngine();
    const drawer = $("drawer");
    $("scrim").hidden = false;
    requestAnimationFrame(() => { $("scrim").classList.add("is-open"); drawer.classList.add("is-open"); });
    drawer.setAttribute("aria-hidden", "false");
    document.body.classList.add("drawer-open");
    $("panel-open").setAttribute("aria-expanded", "true");
    setTimeout(() => $("panel-close").focus({ preventScroll: true }), 50);
  }

  function closePanel() {
    const drawer = $("drawer");
    drawer.classList.remove("is-open");
    $("scrim").classList.remove("is-open");
    drawer.setAttribute("aria-hidden", "true");
    document.body.classList.remove("drawer-open");
    $("panel-open").setAttribute("aria-expanded", "false");
    setTimeout(() => { $("scrim").hidden = true; }, 260);
    if (opener && document.contains(opener)) opener.focus({ preventScroll: true });
  }

  // Клик по цитате в ответе: панель со страницей руководства, цитата подсвечена.
  window.openManualPanel = async function (citation, toggle) {
    $("drawer-title").textContent = "Руководство и двигатель";
    $("drawer-doc").textContent = `${citation.document_id}, страница ${citation.pdf_page}` +
      (citation.printed_page ? ` (печатная ${citation.printed_page})` : "");
    $("drawer-pdf").href = pdfLink(citation);
    $("drawer-manual").hidden = false;
    openPanel(toggle);
    const view = $("drawer-page");
    delete view.dataset.loaded;
    await loadPageInto(citation, view);
    const mark = view.querySelector(".page-mark");
    if (mark) mark.scrollIntoView({ block: "center" });
    else $("drawer-manual").scrollIntoView({ block: "start" });
  };

  document.addEventListener("DOMContentLoaded", () => {
    $("panel-open").addEventListener("click", (e) => { $("drawer-title").textContent = "Двигатель"; openPanel(e.currentTarget); });
    $("panel-close").addEventListener("click", closePanel);
    $("scrim").addEventListener("click", closePanel);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && $("drawer").classList.contains("is-open")) closePanel(); });
    // Новая машина или сеанс: прежняя страница руководства к ним не относится.
    new MutationObserver(() => {
      if (!$("drawer").classList.contains("is-open")) { $("drawer-manual").hidden = true; $("drawer-page").replaceChildren(); }
      else renderEngine();
    }).observe($("result-body"), { childList: true });
  });
})();
