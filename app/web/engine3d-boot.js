"use strict";

// Объёмный вид двигателя: маленький загрузчик. Ставит под схемой на экране «Где искать неисправность»
// кнопку «Объёмный вид». Сама модель (engine3d.js и vendor/three.module.min.js, около 670 КБ) грузится
// только по нажатию, первая загрузка страницы не тяжелеет. Остальной экран не трогает.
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

  const hasWebGL = () => {
    try {
      const probe = document.createElement("canvas");
      return Boolean(window.WebGLRenderingContext && (probe.getContext("webgl2") || probe.getContext("webgl")));
    } catch (e) {
      return false;
    }
  };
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
  }

  button.addEventListener("click", async () => {
    if (loading) return;
    if (on) { show(false); return; }
    show(true);
    if (api) return;
    if (!hasWebGL()) { say("Объёмный вид не поддерживается этим устройством."); return; }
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
        ? "Объёмный вид не поддерживается этим устройством."
        : "Не удалось загрузить объёмный вид. Проверьте связь и нажмите кнопку ещё раз.");
    } finally {
      loading = false;
    }
  });
})();
