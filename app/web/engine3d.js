// Объёмный вид двигателя: условная модель из простых фигур (блок, цилиндры, поршни с шатунами,
// коленвал, головка, поддон), которую можно крутить мышью, пальцем и стрелками.
// Грузится только по кнопке из engine3d-boot.js. Тип двигателя берётся так же, как в car.js:
// engine-types.json, первое подошедшее правило models по модели двигателя машины, иначе запасной тип.
// Рисует по требованию: без движения и на скрытой вкладке кадры не считаются.
import * as THREE from "./vendor/three.module.min.js";

const LIGHT = 0xd9d9d9;
const MID = 0x9a9a9a;
const DARK = 0x555555;
const RED = 0xd32f2f;

// Компоновка по типу схемы: v — два ряда под углом 90°, n — цилиндров в ряду, phases — углы колен вала.
const LAYOUTS = {
  inline4_petrol: { v: false, n: 4, phases: [0, 180, 180, 0], words: "рядный, 4 цилиндра" },
  inline4_diesel: { v: false, n: 4, phases: [0, 180, 180, 0], words: "рядный, 4 цилиндра" },
  inline6_diesel: { v: false, n: 6, phases: [0, 120, 240, 240, 120, 0], words: "рядный, 6 цилиндров" },
  v6_diesel: { v: true, n: 3, phases: [0, 120, 240], words: "V-образный, 6 цилиндров" },
  v8_diesel: { v: true, n: 4, phases: [0, 90, 270, 180], words: "V-образный, 8 цилиндров" },
  v8_petrol: { v: true, n: 4, phases: [0, 90, 270, 180], words: "V-образный, 8 цилиндров" },
};
const FALLBACK = LAYOUTS.inline6_diesel;

const BORE = 0.36;      // радиус цилиндра
const THROW = 0.3;      // радиус кривошипа
const ROD = 1.15;       // длина шатуна
const DECK = 1.75;      // верх блока от оси вала
const rad = (deg) => (deg * Math.PI) / 180;
const TAP_MOVE = 6;     // смещение указателя в пикселях, до которого это нажатие, а не поворот
const TAP_RADIUS = 24;  // радиус попадания по красному шарику

function engineModel() {
  // `state` объявлен в app.js; car.js читает его так же.
  const s = typeof state !== "undefined" ? state : null; // eslint-disable-line no-undef
  const fromState = (s && s.view && s.view.diagnostic && s.view.diagnostic.engine_model) || (s && s.vehicle && s.vehicle.engine_model);
  const mark = document.getElementById("home-model");
  return fromState || (mark ? mark.textContent.trim() : "") || "";
}

function typeKey(cfg, model) {
  if (!cfg) return "generic";
  const rule = (cfg.models || []).find((m) => new RegExp(m.pattern, "i").test(model || ""));
  return rule ? rule.type : cfg.fallback || "generic";
}

// Узлы из вероятных причин: те же, что отмечены красными точками на плоской схеме.
function activeParts(cfg, figure) {
  const ids = new Set();
  if (!cfg || !cfg.parts) return ids;
  figure.querySelectorAll(".engine-dot").forEach((dot) => {
    const label = dot.getAttribute("aria-label") || "";
    Object.entries(cfg.parts).forEach(([id, part]) => { if (label.startsWith(`${part.name}:`)) ids.add(id); });
  });
  return ids;
}

function buildEngine(layout, marks) {
  const root = new THREE.Group();
  const solid = (color) => new THREE.MeshLambertMaterial({ color });
  const mats = {
    light: solid(LIGHT), mid: solid(MID), dark: solid(DARK),
    glass: new THREE.MeshLambertMaterial({ color: LIGHT, transparent: true, opacity: 0.2, depthWrite: false }),
    edge: new THREE.LineBasicMaterial({ color: MID }),
    edgeDark: new THREE.LineBasicMaterial({ color: DARK }),
    mark: new THREE.MeshBasicMaterial({ color: RED, depthTest: false, transparent: true }),
  };
  const anchors = {};
  const anchor = (id, parent, x, y, z) => { if (!anchors[id]) anchors[id] = { parent, pos: [x, y, z] }; };

  const box = (parent, size, pos, mat, edge) => {
    const geo = new THREE.BoxGeometry(size[0], size[1], size[2]);
    const mesh = new THREE.Mesh(geo, mat);
    mesh.position.set(pos[0], pos[1], pos[2]);
    if (edge) mesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo), edge));
    parent.add(mesh);
    return mesh;
  };
  // Цилиндр вдоль оси Y (по умолчанию) или вдоль X (вал, шкив, маховик).
  const tube = (parent, r, len, pos, mat, alongX, open) => {
    const geo = new THREE.CylinderGeometry(r, r, len, 24, 1, Boolean(open));
    if (alongX) geo.rotateZ(Math.PI / 2);
    const mesh = new THREE.Mesh(geo, mat);
    mesh.position.set(pos[0], pos[1], pos[2]);
    parent.add(mesh);
    return mesh;
  };

  const pitch = layout.v ? 1.15 : 1.0;
  const n = layout.n;
  const xs = Array.from({ length: n }, (_, i) => (i - (n - 1) / 2) * pitch);
  const len = n * pitch + 0.35;
  const mid = Math.floor((n - 1) / 2);

  // Коленвал: шатунные шейки со щеками и противовесами, коренные шейки между ними, шкив спереди, маховик сзади.
  const crank = new THREE.Group();
  root.add(crank);
  const half = layout.v ? 0.3 : 0.24;
  xs.forEach((x, i) => {
    const a = rad(layout.phases[i]);
    tube(crank, 0.11, half * 2, [x, THROW * Math.cos(a), THROW * Math.sin(a)], mats.dark, true);
    [-1, 1].forEach((side) => {
      const c = (THROW + 0.12 - 0.42) / 2;
      const web = box(crank, [0.1, THROW + 0.54, 0.34], [x + side * (half + 0.05), c * Math.cos(a), c * Math.sin(a)], mats.mid);
      web.rotation.x = a;
    });
  });
  for (let i = 0; i <= n; i += 1) {
    const x = (i - n / 2) * pitch;
    tube(crank, 0.14, pitch - 2 * half - 0.2 + 0.02, [x, 0, 0], mats.dark, true);
  }
  const front = -len / 2;
  const back = len / 2;
  tube(crank, 0.1, 0.5, [front - 0.2, 0, 0], mats.dark, true);
  tube(crank, 0.34, 0.16, [front - 0.4, 0, 0], mats.mid, true);
  tube(crank, 0.1, 0.4, [back + 0.15, 0, 0], mats.dark, true);
  tube(crank, 0.78, 0.16, [back + 0.36, 0, 0], mats.mid, true);
  anchor("crank", root, front + 0.1, 0, 0);

  // Картер вокруг вала (прозрачный, чтобы вал был виден) и масляный поддон под ним.
  const caseW = layout.v ? 1.5 : 1.2;
  box(root, [len, 1.05, caseW], [0, -0.08, 0], mats.glass, mats.edge);
  box(root, [len * 0.9, 0.5, caseW * 0.8], [0, -0.86, 0], mats.mid, mats.edgeDark);
  anchor("pan", root, 0, -0.86, (caseW * 0.8) / 2);

  // Ряд цилиндров: гильзы, поршни, шатуны, блок, головка, крышка клапанов, свечи или форсунки сверху.
  const bank = (tilt, shift) => {
    const g = new THREE.Group();
    g.rotation.x = tilt;
    g.position.x = shift;
    root.add(g);
    const low = layout.v ? 0.72 : 0.45;
    box(g, [len, DECK - low, 0.98], [0, (DECK + low) / 2, 0], mats.glass, mats.edge);
    xs.forEach((x, i) => {
      const phi = rad(layout.phases[i]) - tilt;
      const py = THROW * Math.cos(phi);
      const pz = THROW * Math.sin(phi);
      const pin = py + Math.sqrt(ROD * ROD - pz * pz);
      tube(g, BORE + 0.03, DECK - 0.78, [x, (DECK + 0.78) / 2, 0], mats.glass, false, true);
      tube(g, BORE, 0.4, [x, pin + 0.06, 0], mats.light);
      tube(g, BORE + 0.005, 0.04, [x, pin + 0.18, 0], mats.dark);
      const rod = box(g, [0.1, ROD, 0.12], [x, (py + pin) / 2, pz / 2], mats.mid);
      rod.rotation.x = Math.atan2(-pz, pin - py);
      tube(g, 0.045, 0.34, [x, DECK + 0.62, 0], mats.dark);
      if (i === mid) {
        anchor("pistons", g, x, pin + 0.06, 0.2);
        anchor("injector", g, x, DECK + 0.8, 0);
        anchor("spark", g, x, DECK + 0.8, 0);
        anchor("coil", g, x, DECK + 0.8, 0);
      }
    });
    box(g, [len, 0.36, 1.02], [0, DECK + 0.18, 0], mats.light, mats.edgeDark);
    box(g, [len * 0.94, 0.2, 0.8], [0, DECK + 0.46, 0], mats.mid, mats.edgeDark);
    anchor("head", g, -len / 2 + 0.3, DECK + 0.18, 0.51);
    anchor("valves", g, xs[n - 1], DECK + 0.36, 0.3);
    anchor("cam", g, xs[0] + pitch / 2, DECK + 0.56, 0);
  };
  if (layout.v) { bank(rad(45), 0.13); bank(rad(-45), -0.13); } else bank(0, 0);

  // Красный шарик на узле из вероятных причин. Виден сквозь детали, чтобы не терялся при повороте.
  marks.forEach((id) => {
    const at = anchors[id];
    if (!at) return;
    const dot = new THREE.Mesh(new THREE.SphereGeometry(0.13, 20, 14), mats.mark);
    dot.position.set(at.pos[0], at.pos[1], at.pos[2]);
    dot.renderOrder = 10;
    dot.userData.part = id;
    at.parent.add(dot);
  });
  return root;
}

function dispose(root) {
  root.traverse((node) => {
    if (node.geometry) node.geometry.dispose();
    if (node.material) node.material.dispose();
  });
}

// fit: насколько близко камера (меньше — крупнее); в низкой широкой панели модель показываем крупнее.
export async function mount(view, figure, fit = 0.8) {
  let cfg = null;
  try {
    cfg = await fetch("engine-types.json").then((r) => (r.ok ? r.json() : null));
  } catch (e) {
    cfg = null; // без описания типов показываем запасной рядный двигатель без пометок
  }

  const canvas = document.createElement("canvas");
  canvas.tabIndex = 0;
  canvas.setAttribute("role", "img");
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: "low-power" });
  } catch (e) {
    const err = new Error("WebGL недоступен");
    err.name = "E3DUnsupported";
    throw err;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setClearColor(0xffffff, 1);
  view.append(canvas);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(32, 4 / 3, 0.1, 100);
  scene.add(new THREE.AmbientLight(0xffffff, 2.1));
  const sun = new THREE.DirectionalLight(0xffffff, 1.5);
  sun.position.set(-0.6, 1, 0.8); // свет идёт от камеры: тени на деталях не меняются при повороте
  camera.add(sun);
  camera.add(sun.target);
  sun.target.position.set(0, 0, -1);
  scene.add(camera);

  const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let model = null;
  let modelKey = "";
  let radius = 3;
  const center = new THREE.Vector3();
  let yaw = -0.7;
  let pitch = 0.32;
  let auto = !reduce;   // медленный поворот до первого касания
  let touched = false;
  let active = false;
  let frame = 0;
  let last = 0;

  let dead = false;
  const visible = () => !dead && active && !document.hidden && canvas.isConnected && canvas.offsetParent !== null;

  function place() {
    const aspect = camera.aspect;
    const v = rad(camera.fov) / 2;
    const h = Math.atan(Math.tan(v) * aspect);
    const dist = radius * Math.max(fit / Math.sin(v), 0.92 / Math.sin(h)); // по высоте fit, по ширине модель целиком
    camera.position.set(
      center.x + dist * Math.sin(yaw) * Math.cos(pitch),
      center.y + dist * Math.sin(pitch),
      center.z + dist * Math.cos(yaw) * Math.cos(pitch),
    );
    camera.lookAt(center);
  }

  function draw(now) {
    frame = 0;
    if (!visible()) return;
    if (auto) {
      yaw += Math.min(now - (last || now), 100) * 0.00025;
      last = now;
    }
    place();
    renderer.render(scene, camera);
    if (auto) invalidate();
  }
  function invalidate() {
    if (!frame && visible()) frame = requestAnimationFrame(draw);
  }

  function resize() {
    if (dead) return;
    const w = view.clientWidth;
    const h = view.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    invalidate();
  }

  // Модель пересобирается, когда сменилась машина или набор отмеченных узлов.
  function sync() {
    const key = typeKey(cfg, engineModel());
    const layout = LAYOUTS[key] || FALLBACK;
    const marks = [...activeParts(cfg, figure)].sort();
    const next = `${key}|${marks.join(",")}`;
    if (next === modelKey && model) return;
    modelKey = next;
    if (model) { scene.remove(model); dispose(model); }
    model = buildEngine(layout, marks);
    scene.add(model);
    const sphere = new THREE.Box3().setFromObject(model).getBoundingSphere(new THREE.Sphere());
    center.copy(sphere.center);
    radius = sphere.radius;
    // До первого касания V-образный показан спереди (виден развал рядов), рядный в три четверти.
    if (!touched) { yaw = layout.v ? -1.2 : -0.7; pitch = layout.v ? 0.22 : 0.32; }
    const label = cfg && cfg.types && cfg.types[key] ? cfg.types[key].label : layout.words;
    canvas.setAttribute("aria-label", `Объёмная условная модель двигателя: ${label}. Поворачивается мышью, пальцем или стрелками.`);
    canvas.dataset.layout = `${layout.v ? "v" : "inline"}${layout.v ? layout.n * 2 : layout.n}`;
    canvas.dataset.marks = String(marks.length);
    invalidate();
  }

  // Красные шарики на экране: координаты внутри canvas в CSS-пикселях. Нужны для нажатия и для теста.
  function markers() {
    if (!model || dead) return [];
    place();
    camera.updateMatrixWorld(true);
    model.updateMatrixWorld(true);
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    const out = [];
    const v = new THREE.Vector3();
    model.traverse((node) => {
      if (!node.userData || !node.userData.part) return;
      node.getWorldPosition(v).project(camera);
      if (v.z > 1) return;
      out.push({ part: node.userData.part, x: ((v.x + 1) / 2) * w, y: ((1 - v.y) / 2) * h });
    });
    return out;
  }
  // Нажатие без перетаскивания: ближайший шарик в щадящем радиусе открывает ту же карточку, что точка на схеме.
  function pick(clientX, clientY) {
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    let best = null;
    markers().forEach((m) => {
      const d = Math.hypot(m.x - x, m.y - y);
      if (d <= TAP_RADIUS && (!best || d < best.d)) best = { d, part: m.part };
    });
    if (!best) return;
    const dot = [...figure.querySelectorAll(".engine-dot")].find((b) => b.dataset.part === best.part);
    if (dot) dot.click();
  }
  // Для проверки в браузере: где сейчас шарики (координаты окна).
  window.__e3dMarkers = () => {
    const rect = canvas.getBoundingClientRect();
    return markers().map((m) => ({ part: m.part, x: rect.left + m.x, y: rect.top + m.y }));
  };

  // Свой простой поворот вокруг модели: один указатель, без приближения.
  let drag = null;
  const stopAuto = () => { auto = false; touched = true; };
  canvas.addEventListener("pointerdown", (e) => {
    if (!e.isPrimary || (e.pointerType === "mouse" && e.button !== 0)) return;
    stopAuto();
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, moved: 0 };
    canvas.setPointerCapture(e.pointerId);
    canvas.classList.add("is-drag");
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    drag.moved = Math.max(drag.moved, Math.hypot(e.clientX - drag.x0, e.clientY - drag.y0));
    yaw -= (e.clientX - drag.x) * 0.009;
    pitch = Math.max(-1.3, Math.min(1.3, pitch + (e.clientY - drag.y) * 0.009));
    drag.x = e.clientX;
    drag.y = e.clientY;
    invalidate();
  });
  const release = (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const tap = e.type === "pointerup" && drag.moved < TAP_MOVE;
    drag = null;
    canvas.classList.remove("is-drag");
    if (tap) pick(e.clientX, e.clientY);
  };
  canvas.addEventListener("pointerup", release);
  canvas.addEventListener("pointercancel", release);
  canvas.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: [-0.15, 0], ArrowRight: [0.15, 0], ArrowUp: [0, 0.12], ArrowDown: [0, -0.12] }[e.key];
    if (!step) return;
    e.preventDefault();
    stopAuto();
    yaw += step[0];
    pitch = Math.max(-1.3, Math.min(1.3, pitch + step[1]));
    invalidate();
  });
  canvas.addEventListener("webglcontextlost", (e) => { e.preventDefault(); });
  canvas.addEventListener("webglcontextrestored", () => invalidate());

  const watchers = [];
  if (typeof ResizeObserver !== "undefined") { const ro = new ResizeObserver(resize); ro.observe(view); watchers.push(ro); }
  else window.addEventListener("resize", resize);
  document.addEventListener("visibilitychange", () => { last = 0; invalidate(); });
  window.addEventListener("hashchange", () => { last = 0; setTimeout(() => { resize(); invalidate(); }, 0); });
  const mo = new MutationObserver(() => { if (active) sync(); });
  mo.observe(figure, { childList: true });
  watchers.push(mo);

  return {
    setActive(flag) {
      active = Boolean(flag);
      if (!active) return;
      last = 0;
      sync();
      resize();
      invalidate();
    },
    // Освобождает WebGL-контекст: на странице держим один объёмный вид.
    destroy() {
      if (dead) return;
      dead = true;
      active = false;
      if (frame) cancelAnimationFrame(frame);
      watchers.forEach((w) => w.disconnect());
      if (model) { scene.remove(model); dispose(model); model = null; }
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
    },
  };
}
