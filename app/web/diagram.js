"use strict";

// Схема двигателя над заключением. Подсвечивает узлы, которые названы в самом тексте заключения
// (клапаны, головка блока, распредвал и так далее). Логику экрана не трогает: только читает текст
// блока #result-body и вставляет рисунок. Нет названного узла, схемы нет.
(function () {
  const PARTS = [
    { id: "valves", name: "клапаны", re: /клапан|зазор|толкател/i },
    { id: "head", name: "головка блока", re: /головк|гбц/i },
    { id: "cam", name: "распредвал", re: /распредел|распредвал/i },
    { id: "pistons", name: "поршни", re: /поршн|компресси/i },
    { id: "crank", name: "коленвал", re: /коленчат|коленвал|шатун/i },
    { id: "pan", name: "масляный поддон", re: /поддон|уровень масла|давление масла/i },
  ];

  const LABELS = [
    { id: "head", word: "головка", x: 290, y: 24, ly: 12 },
    { id: "cam", word: "распредвал", x: 283, y: 38, ly: 40 },
    { id: "valves", word: "клапаны", x: 256, y: 66, ly: 68 },
    { id: "pistons", word: "поршни", x: 266, y: 105, ly: 105 },
    { id: "crank", word: "коленвал", x: 289, y: 160, ly: 150 },
    { id: "pan", word: "поддон", x: 270, y: 177, ly: 180 },
  ];
  const NS = "http://www.w3.org/2000/svg";
  const CYL = [78, 160, 242];
  const svgNode = (tag, attrs = {}, ...kids) => {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
    kids.forEach((kid) => node.appendChild(kid));
    return node;
  };

  function buildSvg(active) {
    const g = (id, ...kids) => svgNode("g", { "data-part": id, class: active.has(id) ? "on" : "off" }, ...kids);
    const svg = svgNode("svg", { viewBox: "0 0 400 190", role: "img", class: "machine-svg",
      "aria-label": `Схема двигателя. Подсвечено: ${PARTS.filter((p) => active.has(p.id)).map((p) => p.name).join(", ")}` },
      // блок цилиндров, всегда спокойным контуром
      svgNode("rect", { class: "frame", x: 30, y: 70, width: 260, height: 78, rx: 6 }),
      g("head", svgNode("rect", { x: 30, y: 22, width: 260, height: 48, rx: 6 })),
      g("cam", svgNode("line", { x1: 44, y1: 38, x2: 276, y2: 38 }),
        ...CYL.map((x) => svgNode("circle", { cx: x, cy: 38, r: 7 }))),
      g("valves", ...CYL.flatMap((x) => [x - 14, x + 14].map((vx) =>
        svgNode("path", { d: `M${vx} 46 V72 M${vx - 8} 72 H${vx + 8}` })))),
      g("pistons", ...CYL.map((x) => svgNode("rect", { x: x - 24, y: 92, width: 48, height: 26, rx: 3 }))),
      g("crank", svgNode("line", { x1: 40, y1: 160, x2: 280, y2: 160 }),
        ...CYL.map((x) => svgNode("circle", { cx: x, cy: 160, r: 9 }))),
      g("pan", svgNode("path", { d: "M44 170 H276 L262 184 H58 Z" })),
    );
    // Подписи прямо у узлов: тонкая линия и короткое слово. Только у подсвеченных.
    LABELS.filter((l) => active.has(l.id)).forEach((l) => {
      const text = svgNode("text", { x: 306, y: l.ly + 4.5, class: "lbl" });
      text.textContent = l.word;
      svg.append(svgNode("path", { d: `M${l.x} ${l.y} L296 ${l.ly} H300`, class: "lead" }), text);
    });
    return svg;
  }

  function partsIn(root) {
    const text = [...root.querySelectorAll(".claim-text")].map((n) => n.textContent).join(" ");
    return new Set(PARTS.filter((p) => p.re.test(text)).map((p) => p.id));
  }

  function render() {
    const body = document.getElementById("result-body");
    if (!body) return;
    const old = body.querySelector(".machine");
    const heading = [...body.children].find((n) => n.tagName === "H3");
    const answer = body.querySelector(":scope > .answer");
    const active = answer ? partsIn(answer) : new Set();
    const key = [...active].sort().join(",");
    if (old && old.dataset.key === key && (!heading || old.nextElementSibling === heading)) return;
    if (old) old.remove();
    if (!active.size || !heading) return;
    const model = document.getElementById("fact-model");
    const figure = document.createElement("figure");
    figure.className = "machine";
    figure.dataset.key = key;
    const caption = document.createElement("figcaption");
    const lead = document.createElement("strong");
    lead.textContent = "Где искать";
    caption.append(lead, " Подсвечено то, что названо в заключении. Схема условная");
    if (model && model.textContent) {
      const name = document.createElement("span");
      name.className = "nowrap";
      name.textContent = model.textContent;
      caption.append(", двигатель ", name);
    }
    caption.append(".");
    figure.append(buildSvg(active), caption);
    heading.before(figure);
  }

  let busy = false;
  function schedule() {
    if (busy) return;
    busy = true;
    requestAnimationFrame(() => { busy = false; render(); });
  }
  document.addEventListener("DOMContentLoaded", () => {
    const body = document.getElementById("result-body");
    if (body) new MutationObserver(schedule).observe(body, { childList: true });
    schedule();
  });
})();
