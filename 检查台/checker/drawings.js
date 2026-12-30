"use strict";

// The project's own .nibl drawings, listed beside the canvas. It takes the
// place of Studio's built-in examples and keeps the same interface, so opened
// drawings are still restored, refreshed and compared with the picture.
const StudioExamples = (() => {
  const project = Checker.project;
  const drawings = project?.drawings ?? [];
  const layerNames = new Map((project?.layers ?? []).map(layer => [layer.id, layer.name]));
  const fileName = drawing => drawing.title + ".nibl";
  const find = name => drawings.find(drawing => fileName(drawing) === name);
  const rows = new Map();
  const loadTimeoutMs = 30000;
  let actions = null, request = 0, picture = null;

  function decode(data) {
    if (!data) throw Error("画稿数据为空");
    return Uint8Array.fromBase64
      ? Uint8Array.fromBase64(data)
      : Uint8Array.from(atob(data), c => c.charCodeAt(0));
  }

  // Classic scripts also load on file: pages, where fetch cannot read local files.
  function read(drawing) {
    return new Promise((resolve, reject) => {
      const script = document.createElement("script");
      const finish = (settle, value) => {
        clearTimeout(timer);
        script.onload = script.onerror = null;
        script.remove();
        settle(value);
      };
      const timer = setTimeout(() => finish(reject, Error("加载超时，请重试")), loadTimeoutMs);
      script.onload = () => finish(resolve, script);
      script.onerror = () => finish(reject, Error("找不到 data/drawings/" + drawing.id + ".js"));
      script.src = "data/drawings/" + encodeURIComponent(drawing.id) + ".js?v=" + drawing.bytes;
      document.head.append(script);
    });
  }
  const drawingFile = (drawing, script) => new File([decode(script.nibl)], fileName(drawing));

  function loadPicture() {
    picture ??= (async () => {
      const image = new Image();
      image.src = project.orig;
      await image.decode();
      return image;
    })();
    return picture;
  }

  // The part of the finished picture that a drawing covers.
  async function crop(drawing, limit) {
    const image = await loadPicture();
    const [x0, y0, x1, y1] = drawing.box ?? [0, 0, project.w, project.h];
    const kx = image.naturalWidth / project.w, ky = image.naturalHeight / project.h;
    const scale = Math.min(1, limit / Math.max((x1 - x0) * kx, (y1 - y0) * ky));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round((x1 - x0) * kx * scale));
    canvas.height = Math.max(1, Math.round((y1 - y0) * ky * scale));
    canvas.getContext("2d").drawImage(image, x0 * kx, y0 * ky, (x1 - x0) * kx, (y1 - y0) * ky, 0, 0, canvas.width, canvas.height);
    return canvas;
  }

  function mount(given) {
    actions = given;
    const shelf = document.getElementById("shelf");
    shelf.hidden = !drawings.length;
    const heading = document.createElement("header"), list = document.createElement("div");
    heading.className = "strip"; heading.textContent = "Nibelle 画稿";
    list.className = "shelf-list";
    shelf.append(heading, list);
    for (const drawing of drawings) {
      const parts = drawing.layers.map(id => layerNames.get(id) ?? id).join("、");
      const row = document.createElement("button"), text = document.createElement("span");
      const title = document.createElement("strong"), detail = document.createElement("small");
      row.type = "button";
      row.title = drawing.title + "：" + parts;
      title.textContent = drawing.title;
      detail.textContent = drawing.layers.length > 4 ? drawing.layers.length + " 个部件" : parts;
      text.append(title, detail);
      row.append(text);
      row.onclick = () => open(drawing);
      rows.set(drawing.id, row);
      list.append(row);
      crop(drawing, 320).then(canvas => row.prepend(canvas)).catch(() => {});
    }
  }

  function cancelPending() {
    request++;
    for (const row of rows.values()) row.removeAttribute("aria-busy");
  }

  async function open(drawing, {play = false} = {}) {
    cancelPending();
    const mine = request, row = rows.get(drawing.id);
    row.setAttribute("aria-busy", "true");
    try {
      if (!await actions.activate(fileName(drawing))) {
        const script = await read(drawing);
        if (mine !== request) return;
        await actions.open(drawingFile(drawing, script), drawing.bytes);
      }
      // Opening counts as a new request inside Studio, so compare the tab instead.
      if (play && row.getAttribute("aria-current") === "true") await actions.play();
    } catch (error) {
      actions.report("打开失败，" + drawing.title + "（" + error.message + "）");
    } finally {
      row.removeAttribute("aria-busy");
    }
  }

  function openById(id, options) {
    const drawing = drawings.find(item => item.id === id);
    if (drawing) return open(drawing, options);
  }

  // The painting view starts with the first drawing instead of an empty canvas.
  async function openFirst() {
    if (!drawings.length) return;
    const mine = request;
    for (let i = 0; i < 100; i++) {
      if (mine !== request || Checker.view !== "painting") return;
      const state = actions.state();
      if (state === "used") return;
      if (state === "empty") return open(drawings[0]);
      await new Promise(resolve => setTimeout(resolve, 60));
    }
  }

  function shown(tab) {
    const active = tab?.example && find(tab.name);
    for (const [id, row] of rows) {
      if (active?.id === id) row.setAttribute("aria-current", "true");
      else row.removeAttribute("aria-current");
    }
  }

  // A tab kept from last time is replaced once its drawing has been rebuilt.
  function updateFor({name, example}) {
    const drawing = example && find(name);
    if (!drawing || example === drawing.bytes) return null;
    return () => read(drawing).then(script => ({
      get file() { return drawingFile(drawing, script); },
      example: drawing.bytes
    }));
  }

  function referenceFor({name, example}) {
    const drawing = find(name);
    if (!drawing || example !== drawing.bytes || !project.orig) return null;
    return crop(drawing, 4096).then(canvas => new Promise((resolve, reject) => canvas.toBlob(
      blob => blob ? resolve({builtin: true, name: "完成图", blob}) : reject(Error("无法裁切完成图")), "image/webp", .92)));
  }

  return {mount, cancelPending, updateFor, referenceFor, shown, openById, openFirst};
})();
