"use strict";

// Объёмный вид двигателя: маленький загрузчик. Ставит под схемой на экране «Где искать неисправность»
// кнопку «Объёмный вид». Сама модель (engine3d.js и vendor/three.module.min.js, около 670 КБ) грузится
// на экране узлов только по нажатию. В едином виде та же модель стоит в панели главного экрана (вторая
// часть файла): грузится сама после события load, до загрузки видна плоская схема.
const E3D_UNSUPPORTED = "Объёмный вид не поддерживается этим устройством.";
let e3dWebGL = null;
function e3dHasWebGL() {
  if (e3dWebGL !== null) return e3dWebGL;
  try {
    const probe = document.createElement("canvas");
    const gl = window.WebGLRenderingContext && (probe.getContext("webgl2") || probe.getContext("webgl"));
    e3dWebGL = Boolean(gl);
    // Пробный контекст сразу отпускаем: на странице живёт один объёмный вид.
    const lose = gl && gl.getExtension("WEBGL_lose_context");
    if (lose) lose.loseContext();
  } catch (e) {
    e3dWebGL = false;
  }
  return e3dWebGL;
}
// Два места с объёмным видом (панель главного и экран узлов) уступают друг другу единственный WebGL-контекст.
const e3dPeers = { panel: null, nodes: null };

(function () {
  const figure = document.getElementById("topview");
  const section = document.getElementById("scr-nodes");
  if (!figure || !section || document.getElementById("e3d")) return;

  const box = document.createElement("div");
  box.className = "e3d";
  box.id = "e3d";
  const stage = document.createElement("div");
  stage.className = "e3d-stage";
  stage.hidden = true;
  const view = document.createElement("div");
  view.className = "e3d-view";
  const note = document.createElement("p");
  note.className = "e3d-note";
  note.textContent = "Условная модель: показывает устройство, а не ваш двигатель точь-в-точь.";
  stage.append(view, note);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "button e3d-toggle";
  button.textContent = "Объёмный вид";
  button.setAttribute("aria-pressed", "false");
  box.append(stage, button);
  figure.after(box);

  const say = (text) => {
    const p = document.createElement("p");
    p.className = "e3d-msg";
    p.textContent = text;
    view.replaceChildren(p);
  };

  let api = null;      // готовая модель из engine3d.js
  let loading = false;
  let on = false;

  function show(flag) {
    on = flag;
    stage.hidden = !flag;
    section.classList.toggle("e3d-on", flag);
    button.textContent = flag ? "Показать схему" : "Объёмный вид";
    button.setAttribute("aria-pressed", String(flag));
    if (api) api.setActive(flag);
    if (e3dPeers.panel) e3dPeers.panel();
  }
  e3dPeers.nodes = { isOn: () => on, release() { show(false); if (api) { api.destroy(); api = null; view.replaceChildren(); } } };

  button.addEventListener("click", async () => {
    if (loading) return;
    if (on) { show(false); return; }
    show(true);
    if (api) return;
    if (!e3dHasWebGL()) { say(E3D_UNSUPPORTED); return; }
    loading = true;
    say("Загружаю объёмный вид…");
    try {
      const mod = await import("./engine3d.js");
      view.replaceChildren();
      api = await mod.mount(view, figure);
      api.setActive(on);
    } catch (e) {
      api = null;
      say(e && e.name === "E3DUnsupported"
        ? E3D_UNSUPPORTED
        : "Не удалось загрузить объёмный вид. Проверьте связь и нажмите кнопку ещё раз.");
    } finally {
      loading = false;
    }
  });
})();

// Единый вид: объёмная модель прямо в панели главного экрана, переключатель «Схема | 3D», по умолчанию 3D.
(function () {
  const home = document.getElementById("home");
  const hero = document.getElementById("hero");
  if (!home || !hero) return;
  let built = false;

  function build() {
    if (built || !document.body.classList.contains("uni")) return;
    built = true;
    const box = document.createElement("div");
    box.className = "p3d";
    box.id = "p3d";
    const tabs = document.createElement("div");
    tabs.className = "p3d-switch";
    tabs.setAttribute("role", "group");
    tabs.setAttribute("aria-label", "Вид двигателя");
    const tab = (text) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = text;
      tabs.append(b);
      return b;
    };
    const flatTab = tab("Схема");
    flatTab.id = "p3d-flat";
    const solidTab = tab("3D");
    solidTab.id = "p3d-3d";
    const stage = document.createElement("div");
    stage.className = "p3d-stage";
    stage.hidden = true;
    const view = document.createElement("div");
    view.className = "e3d-view";
    const note = document.createElement("p");
    note.className = "e3d-note";
    note.textContent = "Условная модель. Крутите пальцем, красные точки нажимаются.";
    stage.append(view, note);
    box.append(tabs, stage);
    hero.before(box);

    const say = (text) => {
      const p = document.createElement("p");
      p.className = "e3d-msg";
      p.textContent = text;
      view.replaceChildren(p);
    };
    // Сначала плоская схема с точками (Тимофей 28.11: «не нравится, что сначала 3D»), объёмный вид по кнопке «3D».
    let mode = "flat";
    let api = null;
    let loading = false;
    let message = "";      // текст вместо модели: нет WebGL или не загрузилось
    let failed = false;    // после сбоя не грузим заново сами, только по нажатию «3D»
    let asked = false;     // «3D» нажали руками: грузим и не на главном (панель на компьютере видна всегда)
    const isHome = () => document.body.dataset.route === "home" || !document.body.dataset.route;
    const shown = () => home.offsetParent !== null;
    const nodesOn = () => Boolean(e3dPeers.nodes && e3dPeers.nodes.isOn());

    function paint() {
      const solid = mode === "3d" && Boolean(api || message);
      flatTab.setAttribute("aria-pressed", String(mode !== "3d"));
      solidTab.setAttribute("aria-pressed", String(mode === "3d"));
      stage.hidden = !solid;
      document.body.classList.toggle("p3d-on", solid);
      if (api) api.setActive(solid);
    }
    function drop() {
      if (!api) return;
      api.destroy();
      api = null;
      view.replaceChildren();
    }
    async function update() {
      const want = mode === "3d" && !nodesOn() && shown() && (isHome() || asked);
      if (!want) { drop(); if (mode !== "3d" || nodesOn()) message = ""; paint(); return; }
      if (api || loading) { paint(); return; }
      if (!e3dHasWebGL()) { message = E3D_UNSUPPORTED; say(message); paint(); return; }
      if (failed) { paint(); return; }
      loading = true;
      try {
        const mod = await import("./engine3d.js");
        const made = await mod.mount(view, hero, 0.6);
        const still = mode === "3d" && !nodesOn() && shown();
        if (still) { message = ""; view.querySelectorAll(".e3d-msg").forEach((m) => m.remove()); api = made; } else made.destroy();
      } catch (e) {
        failed = true;
        message = e && e.name === "E3DUnsupported" ? E3D_UNSUPPORTED : "Не удалось загрузить объёмный вид. Проверьте связь и нажмите «3D» ещё раз.";
        say(message);
      } finally {
        loading = false;
      }
      paint();
    }
    e3dPeers.panel = update;

    flatTab.addEventListener("click", () => { mode = "flat"; update(); });
    solidTab.addEventListener("click", () => {
      mode = "3d";
      asked = true;
      failed = false;
      message = "";
      if (nodesOn()) e3dPeers.nodes.release();
      update();
    });
    window.addEventListener("hashchange", () => setTimeout(() => {
      // Вернулись на главный: единственный контекст переходит панели.
      if (isHome() && mode === "3d" && nodesOn()) e3dPeers.nodes.release();
      update();
    }, 0));
    paint();
    // three.js (около 670 КБ) не мешает первой отрисовке: грузится после события load, в свободную минуту.
    const later = () => (window.requestIdleCallback ? window.requestIdleCallback(update, { timeout: 1500 }) : setTimeout(update, 200));
    if (document.readyState === "complete") later(); else window.addEventListener("load", later, { once: true });
  }
  build();
  document.addEventListener("DOMContentLoaded", build);
  window.addEventListener("load", build);
})();
