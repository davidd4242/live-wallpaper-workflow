"use strict";

// One page, two views: the split layers, and Nibelle Studio's painting view.
// This file runs before Studio's own scripts so that it can keep Studio's
// keyboard shortcuts from acting on a drawing that is not on screen.
const Checker = (() => {
  const project = window.SPLIT_PROJECT ?? null;
  const names = ["layers", "painting"];
  const button = {layers: document.getElementById("viewLayers"), painting: document.getElementById("viewPainting")};
  const panel = {layers: document.getElementById("layersView"), painting: document.getElementById("paintingView")};
  const listeners = {layers: [], painting: []};
  const keys = {layers: null, painting: null};
  let current = null;

  function show(name, focus = false) {
    if (focus) button[name].focus();
    if (name === current) return;
    current = name;
    document.body.dataset.view = name;
    for (const other of names) {
      const active = other === name;
      button[other].setAttribute("aria-selected", String(active));
      button[other].tabIndex = active ? 0 : -1;
      panel[other].inert = !active;
    }
    // A reload returns to the same view.
    history.replaceState(null, "", "#" + name);
    for (const run of listeners[name]) run();
  }

  for (const name of names) button[name].onclick = () => show(name);

  window.addEventListener("keydown", event => {
    // An open menu answers its own keys.
    if (event.isComposing || Popup.anchor) return;
    if (event.target.closest?.(".views")) {
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        event.stopImmediatePropagation();
        show(names[1 - names.indexOf(current)], true);
      }
      return;
    }
    if (event.target.closest?.("#menus") && /^(Arrow|Enter| )/.test(event.key)) return;
    if (current !== "layers" || document.querySelector("dialog[open]")) return;
    event.stopImmediatePropagation();
    keys.layers?.(event);
  }, true);

  // Light and dark follow the system until the button is used.
  const system = matchMedia("(prefers-color-scheme: dark)"), root = document.documentElement;
  let theme = null;
  function shade(choice = theme) {
    theme = choice;
    if (theme) root.dataset.theme = theme;
    else delete root.dataset.theme;
    root.dataset.shade = root.dataset.theme ?? (system.matches ? "dark" : "light");
  }
  const remembered = {
    get theme() { try { return localStorage.getItem("checker-theme"); } catch { return null; } },
    set theme(value) { try { if (value) localStorage.setItem("checker-theme", value); else localStorage.removeItem("checker-theme"); } catch {} }
  };
  system.addEventListener("change", () => shade());
  document.getElementById("theme").onclick = () => {
    Checker.theme = root.dataset.shade === "dark" ? "light" : "dark";
  };
  shade(["light", "dark"].includes(remembered.theme) ? remembered.theme : null);

  // A drawing dropped on the page belongs to the painting view.
  window.addEventListener("dragenter", event => {
    if (event.dataTransfer?.types.includes("Files")) show("painting");
  }, true);

  return {
    project,
    show,
    get view() { return current; },
    get theme() { return theme; },
    set theme(value) { remembered.theme = value; Motion.swap(() => shade(value)); },
    onShow(name, run) { listeners[name].push(run); },
    onKey(name, run) { keys[name] = run; },
    start() { show(names.includes(location.hash.slice(1)) ? location.hash.slice(1) : "layers"); }
  };
})();
