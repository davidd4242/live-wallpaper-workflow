"use strict";

// The split layers. One textured quad per layer, redrawn only when something
// changes, so a picture with 150 layers stays smooth.
function createLayersView(host, project, {openDrawing}) {
  const line = path => `<svg class="glyph" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${path}"/></svg>`;
  const ICON = {
    pick: "M6.500 3.500v14.200l3.900-3.600 2.600 5.800 2.500-1.100-2.600-5.700 5.300-.2Z",
    pan: "M9 11.500V5.800a1.400 1.400 0 0 1 2.800 0v5.200M11.800 10.500V4.600a1.400 1.400 0 0 1 2.800 0v5.900M14.600 10.600V6a1.400 1.400 0 0 1 2.800 0v6.200M17.400 9.400a1.400 1.400 0 0 1 2.800 0v4.800c0 4-2.900 6.800-6.600 6.800h-1.400c-2 0-3.400-.7-4.600-2.100L4.400 14.600a1.500 1.500 0 0 1 2.300-1.900L9 15",
    zoom: "M17 10.500a6.500 6.500 0 1 1-13 0 6.500 6.500 0 1 1 13 0M15.300 15.300 20.500 20.500M7.500 10.500h6M10.500 7.500v6",
    explode: "M12 2.500 20 6.500l-8 4-8-4ZM4 11.500l8 4 8-4M4 16.500l8 4 8-4",
    up: "M12 19V5M6 11l6-6 6 6", down: "M12 5v14M6 13l6 6 6-6",
    solo: "M4 8V5q0-1 1-1h3M16 4h3q1 0 1 1v3M20 16v3q0 1-1 1h-3M8 20H5q-1 0-1-1v-3M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
    all: "M2.500 12S6 5.500 12 5.500 21.500 12 21.500 12 18 18.500 12 18.500 2.500 12 2.500 12zM14.800 12a2.800 2.800 0 1 1-5.600 0 2.800 2.800 0 1 1 5.600 0",
    character: "M16 7.500a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4.500 20.500q0-6.500 7.500-6.500t7.500 6.500",
    folder: "M3 7V5h6l3 3h9v11H3Z", fold: "M9 6l6 6-6 6", minus: "M5 12h14", plus: "M5 12h14M12 5v14",
    fit: "M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5", search: "M17 10.500a6.500 6.500 0 1 1-13 0 6.500 6.500 0 1 1 13 0M15.300 15.300 20.500 20.500"
  };
  const TOOLS = {
    pick: ["选择部件", "V", "点击画面中的部件，右侧会显示它属于哪一层。"],
    pan: ["拖动", "H", "按住并拖动画面。"],
    zoom: ["放大镜", "Z", "单击放大，按住 Option 或 Alt 再单击则缩小。"],
    explode: ["分层展开", "E", "按住拖动，从侧面查看各层的前后顺序。"]
  };
  const panel = (name, title, body, extra = "") => `
    <section class="panel" data-panel="${name}" aria-label="${title}">
      <header class="strip"><button class="strip-title" aria-expanded="true">${line(ICON.fold)}${title}</button>${extra}</header>
      <div class="panel-body">${body}</div>
    </section>`;
  const iconButton = (name, icon, title) => `<button class="icon" data-do="${name}" title="${title}" aria-label="${title}">${line(ICON[icon])}</button>`;
  host.innerHTML = `
  <div class="wb lv">
    <div class="wb-options" role="group" aria-label="工具选项">
      <span class="tool-name"></span><span class="rule"></span>
      <p class="tool-hint"></p>
      <label data-for="zoom">放大<input data-in="zoom" type="range" min="-1" max="3" step=".01" value="0"></label>
      <label data-for="explode">展开程度<input data-in="explode" type="range" min="0" max="1" step=".001" value="0"></label>
      <button data-for="explode" data-do="flat">收起</button>
      <span class="wb-fill"></span>
      <button data-do="solo" aria-pressed="true" title="单独显示选中的图层（S）">单独查看</button>
      <button data-do="compare" aria-pressed="false" title="查看完整原图（C）">对比原图</button>
      <span class="rule"></span>
      <div class="segments" role="group" aria-label="底色">
        <button data-backdrop="checker" aria-pressed="true">格子</button><button data-backdrop="white" aria-pressed="false">白</button><button data-backdrop="dark" aria-pressed="false">深</button>
      </div>
    </div>
    <div class="wb-rail" role="toolbar" aria-orientation="vertical" aria-label="工具">
      ${Object.entries(TOOLS).map(([name, [title, key]]) => `<button data-tool="${name}" title="${title}（${key}）" aria-label="${title}" aria-keyshortcuts="${key}" aria-pressed="false">${line(ICON[name])}</button>`).join("")}
    </div>
    <div class="wb-doc">
      <div class="strip"><span class="doc-title"></span><small class="doc-size"></small></div>
      <div class="lv-stage">
        <div class="lv-paper"></div>
        <canvas aria-label="分层画面"></canvas>
        <img class="lv-orig" alt="完整原图" hidden>
        <div class="lv-box" hidden></div><div class="lv-box is-hover" hidden></div>
        <div class="lv-note" role="status" hidden></div>
        <div class="lv-load">正在加载图层…</div>
      </div>
    </div>
    <aside class="wb-side" aria-label="面板">
      ${panel("overview", "导航器", `<div class="lv-map"><img alt=""><i class="map-layer" hidden></i><i class="map-view" hidden></i></div>`)}
      ${panel("details", "内容", `<div class="lv-card" aria-live="polite"></div>`)}
      ${panel("layers", "图层", `
        <div class="lv-find"><span class="search">${line(ICON.search)}<input type="search" placeholder="查找部件" aria-label="查找部件"></span></div>
        <div class="lv-made" role="group" aria-label="制作方式"></div>
        <div class="lv-tree"></div>
        <footer class="panel-foot">
          ${iconButton("previous", "up", "上一层（↑）")}${iconButton("next", "down", "下一层（↓）")}<span class="rule"></span>
          ${iconButton("all", "all", "全部显示")}${iconButton("character", "character", "只看人物")}<span class="wb-fill"></span><small class="lv-count"></small>
        </footer>`)}
    </aside>
    <footer class="wb-status">
      <div class="zoombar">${iconButton("zoomOut", "minus", "缩小（-）")}<output></output>${iconButton("zoomIn", "plus", "放大（+）")}<span class="rule"></span><button data-do="fit" title="适应画面（F）">${line(ICON.fit)}适应</button></div>
      <span class="lv-status"></span>
    </footer>
  </div>`;
  const $ = selector => host.querySelector(selector);
  const each = (selector, run) => host.querySelectorAll(selector).forEach(run);
  const canvas = $("canvas"), stage = $(".lv-stage"), paper = $(".lv-paper"), original = $(".lv-orig"), loading = $(".lv-load");
  const nothing = {key() {}, resize() {}, command: name => ({label: name, disabled: true}), panels: () => []};
  const fail = text => { loading.hidden = false; loading.textContent = text; return nothing; };
  if (!project) return fail("没有图层数据。请先用 tools/wallpaper.py checker 生成 data/project.js，再打开此页。");

  const MADE = {
    original: ["原图", "直接从原图拆出的像素。"],
    generated: ["AI 补画", "用图像生成修复，或补全被遮住的部分。"],
    nibelle: ["Nibelle", "用 SVG 笔画补画，再由 GPU 渲染到图层。"],
    code: ["程序", "用程序分离或整理的像素。"]
  };
  const MOTION = {rotate: "摆动", chain: "成串飘动", float: "浮动", breathe: "呼吸", fall: "飘落"};
  const BLEND = {normal: "正常", screen: "滤色", multiply: "色彩增值", additive: "线性加亮"};
  const W = project.w, H = project.h, layers = project.layers;
  const byId = new Map(layers.map(layer => [layer.id, layer]));
  const drawings = new Map((project.drawings ?? []).map(drawing => [drawing.id, drawing]));
  const characterGroups = new Set(project.groups.filter(group => group.character).map(group => group.name));
  for (const layer of layers) layer.on = !layer.hidden;

  const options = {alpha: true, premultipliedAlpha: true, antialias: true, preserveDrawingBuffer: true};
  const webgl2 = canvas.getContext("webgl2", options), gl = webgl2 || canvas.getContext("webgl", options);
  if (!gl) return fail("当前浏览器不支持 WebGL，请用 Chrome 或 Safari 打开。");
  $(".doc-title").textContent = project.title;
  $(".doc-size").textContent = W + " × " + H;
  $(".lv-map").style.aspectRatio = W + "/" + H;
  if (project.orig) original.src = $(".lv-map img").src = project.orig;

  // zoom is relative to the size that fits the stage. solo is a mode: while it
  // is on, the selected layer is shown alone.
  const START = {explode: 0, zoom: 1, panX: 0, panY: 0, turnY: -.62, turnX: .2, near: false};
  const MIN = .5, MAX = 8;
  const view = {...START, selected: null, solo: true, compare: false, tool: "pick"};
  const size = {w: 1, h: 1, fit: 1, density: 1};
  const clamp = (x, low, high) => Math.max(low, Math.min(high, x));
  const alone = () => view.solo && view.selected ? byId.get(view.selected) : null;

  // ---------- motion ----------
  // `view` is where the picture is heading. These say how far it has come:
  // `spread` pulls the layers apart, `fade` leads from the scene that was shown
  // to the new one, `travelled` moves the view, `frame` moves the selection box.
  const {mediumMin: SHORT, medium: LONG, mediumMax: FULL} = Motion.TIME;
  const spread = new Motion.Tween(0), fade = new Motion.Tween(1), travelled = new Motion.Tween(1), frame = new Motion.Tween(1);
  const runs = [spread, fade, travelled, frame];
  const mix = (a, b, t) => a + (b - a) * t;
  let scene = null, leaving = null, cameraFrom = null, cameraTo = null;

  // One layer alone, or every layer that is switched on.
  function currentScene() {
    const only = alone(), on = only ? [only] : layers.filter(layer => layer.on);
    return {only, on, key: only ? "=" + only.id : on.map(layer => layer.id).join()};
  }
  function changeScene() {
    const next = currentScene();
    if (scene?.key === next.key) return;
    // A change in the middle of a fade carries on from whichever scene is clearer.
    if (!leaving || fade.value > .5) leaving = scene;
    scene = next;
    fade.snap(leaving ? 0 : 1); fade.aim(1, LONG);
    if (!fade.moving) leaving = null;
  }
  function pullApart(value, length) {
    if (length && value === spread.to) return;
    const now = spread.value;
    for (const layer of layers) layer.from = spread.moving ? layer.apart ?? now : now;
    spread.aim(value, length);
  }
  // Everything arrives at once, for a saved picture or a page that is not in sight.
  function settle() {
    for (const run of runs) run.snap(run.to);
    leaving = null; draw();
  }

  // ---------- drawing ----------
  const shader = (type, source) => {
    const item = gl.createShader(type);
    gl.shaderSource(item, source); gl.compileShader(item);
    if (!gl.getShaderParameter(item, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(item));
    return item;
  };
  const program = gl.createProgram();
  gl.attachShader(program, shader(gl.VERTEX_SHADER, "attribute vec3 p;attribute vec4 u;varying vec4 v;void main(){v=u;gl_Position=vec4(p.xy*p.z,0.,p.z);}"));
  gl.attachShader(program, shader(gl.FRAGMENT_SHADER, "precision mediump float;varying vec4 v;uniform sampler2D t,c;uniform float a,clip;void main(){vec4 q=texture2D(t,v.xy,-.6)*a;if(clip>.5){vec2 k=v.zw;q*=texture2D(c,k).a*step(0.,k.x)*step(0.,k.y)*step(k.x,1.)*step(k.y,1.);}gl_FragColor=q;}"));
  gl.linkProgram(program); gl.useProgram(program);
  const attribute = name => gl.getAttribLocation(program, name), uniform = name => gl.getUniformLocation(program, name);
  const P = attribute("p"), U = attribute("u"), alphaAt = uniform("a"), clipAt = uniform("clip"), corners = new Float32Array(28);
  gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
  const sheet = {texture: null, buffer: gl.createFramebuffer(), w: 0, h: 0};
  gl.enableVertexAttribArray(P); gl.enableVertexAttribArray(U);
  gl.vertexAttribPointer(P, 3, gl.FLOAT, false, 28, 0); gl.vertexAttribPointer(U, 4, gl.FLOAT, false, 28, 12);
  gl.enable(gl.BLEND); gl.uniform1i(uniform("t"), 0); gl.uniform1i(uniform("c"), 1);

  function texture(image) {
    const item = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, item);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
    if (webgl2) gl.generateMipmap(gl.TEXTURE_2D);
    for (const [name, value] of [[gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE],
      [gl.TEXTURE_MIN_FILTER, webgl2 ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR]]) gl.texParameteri(gl.TEXTURE_2D, name, value);
    return item;
  }

  // A layer that reaches past the picture is shown whole, with the picture area marked.
  function wholeOf(layer) {
    const x0 = Math.min(0, layer.x), y0 = Math.min(0, layer.y), x1 = Math.max(W, layer.x + layer.w), y1 = Math.max(H, layer.y + layer.h);
    const beyond = x0 < -20 || y0 < -20 || x1 > W + 20 || y1 > H + 20;
    return beyond ? [(x0 + x1) / 2, (y0 + y1) / 2, Math.min(W / (x1 - x0), H / (y1 - y0))] : [W / 2, H / 2, 1];
  }
  // The picture point at the middle of the stage, and screen pixels per picture unit.
  const baseOf = () => { const only = alone(); return only && !view.explode ? wholeOf(only) : [W / 2, H / 2, 1]; };
  const reach = base => size.fit * (1 - .46 * view.explode) * base[2];
  function goal() {
    const base = baseOf();
    return {cx: base[0] + view.panX, cy: base[1] + view.panY, k: view.zoom * reach(base), zoom: view.zoom, whole: base[2] !== 1};
  }
  // Zooming by equal steps, around the one point that both views show in the same place.
  function camera() {
    const a = cameraFrom, b = cameraTo ?? goal(), t = travelled.value;
    if (!a || t >= 1) return b;
    const k = a.k * (b.k / a.k) ** t, u = Math.abs(1 / a.k - 1 / b.k) < 1e-9 ? t : (1 / a.k - 1 / k) / (1 / a.k - 1 / b.k);
    return {cx: mix(a.cx, b.cx, u), cy: mix(a.cy, b.cy, u), k, zoom: a.zoom * (b.zoom / a.zoom) ** t, whole: b.whole};
  }
  function moveCamera(length = 0) {
    const next = goal(), now = camera();
    if (length && cameraTo && ["cx", "cy", "k"].every(name => Math.abs(cameraTo[name] - next[name]) < 1e-6)) return;
    cameraFrom = now; cameraTo = next;
    travelled.snap(length ? 0 : 1); travelled.aim(1, length);
  }
  // A hand on the picture takes over from wherever it has got to.
  function hold() {
    if (!travelled.moving) return;
    const now = camera(), base = baseOf();
    Object.assign(view, {zoom: clamp(now.k / reach(base), MIN, MAX), panX: now.cx - base[0], panY: now.cy - base[1]});
    moveCamera();
  }
  function put(item, {cx, cy, k}, x, y, w, h) {
    Object.assign(item.style, {left: size.w / 2 + (x - cx) * k + "px", top: size.h / 2 + (y - cy) * k + "px", width: w * k + "px", height: h * k + "px"});
  }

  let queued = false;
  function redraw() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(time => {
      queued = false;
      let moving = false;
      for (const run of runs) moving = run.tick(time) || moving;
      if (!fade.moving) leaving = null;
      draw();
      if (moving) redraw();
    });
  }

  let drawn = [];
  function draw() {
    const at = camera(), e = spread.value;
    paper.style.opacity = clamp(1 - e * 40, 0, 1);
    paper.classList.toggle("is-marked", at.whole);
    put(paper, at, 0, 0, W, H); put(original, at, 0, 0, W, H);
    readout(at, e);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.disable(gl.SCISSOR_TEST); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    if (scene && leaving) {
      // Each scene is put together first and faded as one picture. Fading its
      // layers one by one would let the parts hidden behind them show through.
      const t = fade.value;
      drawn = [];
      blend(leaving, at, e, 1 - t); blend(scene, at, e, t);
    } else if (scene) drawn = render(scene, at, e);
    marks(at);
  }
  function blend(from, at, e, weight) {
    if (sheet.w !== canvas.width || sheet.h !== canvas.height) {
      if (sheet.texture) gl.deleteTexture(sheet.texture);
      Object.assign(sheet, {texture: gl.createTexture(), w: canvas.width, h: canvas.height});
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, sheet.texture);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, sheet.w, sheet.h, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      for (const [name, value] of [[gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE], [gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR]]) gl.texParameteri(gl.TEXTURE_2D, name, value);
      gl.bindFramebuffer(gl.FRAMEBUFFER, sheet.buffer);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, sheet.texture, 0);
    }
    gl.bindFramebuffer(gl.FRAMEBUFFER, sheet.buffer);
    gl.disable(gl.SCISSOR_TEST); gl.clear(gl.COLOR_BUFFER_BIT);
    const list = render(from, at, e);
    if (from === scene) drawn = list;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.disable(gl.SCISSOR_TEST); gl.blendFunc(gl.ONE, gl.ONE);
    for (let q = 0; q < 4; q++) { const s = q & 1, t = q >> 1; corners.set([s * 2 - 1, t * 2 - 1, 1, s, t, 0, 0], q * 7); }
    gl.bufferData(gl.ARRAY_BUFFER, corners, gl.DYNAMIC_DRAW);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, sheet.texture);
    gl.uniform1f(alphaAt, weight); gl.uniform1f(clipAt, 0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  function render({only, on}, {cx, cy, k}, e) {
    const flat = e === 0 && !spread.moving, list = [], shown = on.length;
    // Parts that reach past the picture are cut at its edge, as in the finished
    // wallpaper. The cut opens up as the layers come apart.
    if (!only && e < .25) {
      const d = size.density, more = Math.max(size.w, size.h) * (e / .25) ** 2;
      const x0 = Math.round((size.w / 2 - cx * k - more) * d), y0 = Math.round((size.h / 2 - (H - cy) * k - more) * d);
      gl.enable(gl.SCISSOR_TEST);
      gl.scissor(x0, y0, Math.max(0, Math.round((W * k + more * 2) * d)), Math.max(0, Math.round((H * k + more * 2) * d)));
    }
    const ay = view.turnY * Math.min(1, e * 3), ax = view.turnX * Math.min(1, e * 3);
    const ca = Math.cos(ay), sa = Math.sin(ay), cb = Math.cos(ax), sb = Math.sin(ax), depth = 1.05 * W * size.fit;
    // Going from one layer alone to the next, the new one comes up to its size.
    const grown = only && leaving?.only && scene.only === only ? mix(.94, 1, fade.value) : 1;
    on.forEach((layer, index) => {
      if (!layer.texture) return;
      // The outermost layers leave first and come home last, so none passes another.
      const out = shown > 1 ? Math.abs(index * 2 / (shown - 1) - 1) : 0, late = .35 * (spread.to > spread.from ? 1 - out : out);
      layer.apart = spread.moving ? mix(layer.from, spread.to, spread.part(late, late + .65)) : e;
      const z = only ? 0 : (index - shown / 2) * layer.apart * .65 * W * size.fit / Math.max(1, shown), screen = layer.blend === "screen" && !only;
      if (screen) gl.blendFuncSeparate(gl.ONE, gl.ONE_MINUS_SRC_COLOR, gl.ZERO, gl.ONE);
      else gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      const mask = layer.clip && !only && byId.get(layer.clip), quad = [];
      for (let q = 0; q < 4; q++) {
        const s = q & 1, t = q >> 1, px = layer.x + layer.w * (.5 + (s - .5) * grown), py = layer.y + layer.h * (.5 + (t - .5) * grown);
        const x = (px - cx) * k, y = (py - cy) * k, zz = z * view.zoom;
        const X = x * ca + zz * sa, Z = -x * sa + zz * ca, Y = y * cb - Z * sb, far = y * sb + Z * cb;
        const w = flat ? 1 : Math.max(.05, 1 - far / depth);
        corners.set([X / w / (size.w / 2), -Y / w / (size.h / 2), w, s, t, mask ? (px - mask.x) / mask.w : 0, mask ? (py - mask.y) / mask.h : 0], q * 7);
        quad.push([size.w / 2 + X / w, size.h / 2 + Y / w, 1 / w, s, t]);
      }
      list.push({layer, quad});
      gl.bufferData(gl.ARRAY_BUFFER, corners, gl.DYNAMIC_DRAW);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, layer.texture);
      if (mask) { gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, mask.texture); }
      gl.uniform1f(alphaAt, 1); gl.uniform1f(clipAt, mask ? 1 : 0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    });
    return list;
  }

  // Boxes on the picture and in the navigator.
  let hovered = null, framed = null;
  const boxes = host.querySelectorAll(".lv-box");
  const framePart = name => framed.start ? mix(framed.start[name], framed.layer[name], frame.value) : framed.layer[name];
  function marks(at) {
    const chosen = view.selected && byId.get(view.selected);
    const sees = layer => layer && !view.explode && !view.compare ? layer : null;
    const held = sees(alone() ? null : chosen), over = sees(hovered !== chosen ? hovered : null);
    if (held && held !== framed?.layer) {
      const start = framed && Object.fromEntries(["x", "y", "w", "h"].map(name => [name, framePart(name)]));
      framed = {layer: held, start};
      frame.snap(start ? 0 : 1); frame.aim(1, SHORT);
      if (frame.moving) redraw();
    } else if (!held) framed = null;
    boxes[0].hidden = !held; boxes[1].hidden = !over;
    if (held) put(boxes[0], at, framePart("x"), framePart("y"), framePart("w"), framePart("h"));
    if (over) put(boxes[1], at, over.x, over.y, over.w, over.h);
    const inside = (item, x0, y0, x1, y1) => {
      x0 = clamp(x0, 0, W); y0 = clamp(y0, 0, H); x1 = clamp(x1, 0, W); y1 = clamp(y1, 0, H);
      Object.assign(item.style, {left: x0 / W * 100 + "%", top: y0 / H * 100 + "%", width: (x1 - x0) / W * 100 + "%", height: (y1 - y0) / H * 100 + "%"});
    };
    const place = $(".map-layer"), area = $(".map-view"), {cx, cy, k} = at;
    place.hidden = !chosen;
    if (chosen) inside(place, chosen.x, chosen.y, chosen.x + chosen.w, chosen.y + chosen.h);
    const x0 = cx - size.w / 2 / k, x1 = cx + size.w / 2 / k, y0 = cy - size.h / 2 / k, y1 = cy + size.h / 2 / k;
    area.hidden = view.explode > 0 || (x0 <= 0 && y0 <= 0 && x1 >= W && y1 >= H);
    if (!area.hidden) inside(area, x0, y0, x1, y1);
  }

  // ---------- what is under the pointer ----------
  const probe = Object.assign(document.createElement("canvas"), {width: 1, height: 1}).getContext("2d", {willReadFrequently: true});
  function opacityAt(layer, s, t) {
    if (s < 0 || t < 0 || s >= 1 || t >= 1) return 0;
    const image = layer.image;
    probe.clearRect(0, 0, 1, 1);
    probe.drawImage(image, Math.floor(s * image.naturalWidth), Math.floor(t * image.naturalHeight), 1, 1, 0, 0, 1, 1);
    return probe.getImageData(0, 0, 1, 1).data[3] / 255;
  }
  function within(quad, x, y) {
    for (const [a, b, c] of [[quad[0], quad[1], quad[2]], [quad[1], quad[3], quad[2]]]) {
      const area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]);
      if (!area) continue;
      const v = ((x - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (y - a[1])) / area;
      const w = ((b[0] - a[0]) * (y - a[1]) - (x - a[0]) * (b[1] - a[1])) / area, u = 1 - v - w;
      if (u < 0 || v < 0 || w < 0) continue;
      const q = u * a[2] + v * b[2] + w * c[2];
      return [(u * a[2] * a[3] + v * b[2] * b[3] + w * c[2] * c[3]) / q, (u * a[2] * a[4] + v * b[2] * b[4] + w * c[2] * c[4]) / q];
    }
    return null;
  }
  function layerAt(x, y) {
    let light = null;
    for (let i = drawn.length - 1; i >= 0; i--) {
      const {layer, quad} = drawn[i], at = within(quad, x, y);
      if (!at) continue;
      const mask = layer.clip && byId.get(layer.clip);
      if (mask && !opacityAt(mask, (layer.x + at[0] * layer.w - mask.x) / mask.w, (layer.y + at[1] * layer.h - mask.y) / mask.h)) continue;
      if (opacityAt(layer, ...at) < .25) continue;
      // Light covers everything under it, so it is chosen only when nothing solid is there.
      if (layer.blend !== "screen") return layer;
      light ??= layer;
    }
    return light;
  }

  function resize() {
    const w = stage.clientWidth, h = stage.clientHeight;
    if (!w || !h) return;
    const edge = w > 600 ? 24 : 8, density = Math.min(2, window.devicePixelRatio || 1);
    Object.assign(size, {w, h, density, fit: Math.min((w - edge * 2) / W, (h - edge * 2) / H)});
    canvas.width = Math.round(w * density); canvas.height = Math.round(h * density);
    canvas.style.width = w + "px"; canvas.style.height = h + "px";
    moveCamera(); draw();
  }

  // ---------- list ----------
  const eye = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${ICON.all}"/><path class="x" d="M4 20 20 4"/></svg>`;
  const rows = new Map(), groups = [], order = [];
  const element = (tag, className, text) => {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = text;
    return item;
  };
  const madeOf = layer => (layer.made ?? []).filter(key => MADE[key]);
  const madeText = layer => madeOf(layer).map(key => MADE[key][0]).join("、");
  const dot = key => Object.assign(element("i", "dot"), {title: MADE[key][0]});
  let made = "", query = "";

  function flip(layer) { layer.on = !layer.on; if (view.selected === layer.id && !layer.on) view.selected = null; sync(); }
  function flipGroup(own) {
    const on = !own.some(layer => layer.on);
    for (const layer of own) layer.on = on && !layer.hidden;
    if (on && !own.some(layer => layer.on)) for (const layer of own) layer.on = true;
    view.selected = null; sync();
  }
  function layerMenu(event, layer, row) {
    event.preventDefault();
    if (view.selected !== layer.id) select(layer.id, {near: false});
    const plays = (layer.drawings ?? []).filter(id => drawings.has(id));
    Popup.open(row, [
      {heading: layer.name},
      command("solo"), {label: layer.on ? "隐藏此层" : "显示此层", run: () => flip(layer)},
      {label: `只看“${layer.group}”`, run: () => { for (const other of layers) other.on = other.group === layer.group; view.selected = null; sync(); }},
      command("all"),
      ...plays.length ? [null, ...plays.map(id => ({label: "查看绘画过程：" + drawings.get(id).title, run: () => openDrawing(id)}))] : [],
      null, command("saveLayer")
    ], {label: layer.name, point: {x: event.clientX, y: event.clientY}});
  }

  function buildList() {
    const top = [...layers].reverse();
    for (const {name} of project.groups) {
      const own = top.filter(layer => layer.group === name);
      if (!own.length) continue;
      const block = element("details"), head = element("summary"), title = element("span", "", name), count = element("small"), toggle = element("button", "lv-eye");
      block.open = own.length <= 24;
      toggle.innerHTML = eye;
      toggle.onclick = event => { event.preventDefault(); flipGroup(own); };
      head.append(toggle); head.insertAdjacentHTML("beforeend", `<svg class="fold" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICON.fold}"/></svg>` + line(ICON.folder));
      head.append(title, count); block.append(head);
      for (const layer of own) {
        const row = element("div", "lv-row"), button = element("button", "lv-name"), image = new Image(), dots = element("span", "dots"), show = element("button", "lv-eye");
        image.src = layer.thumb; image.alt = ""; image.loading = "lazy";
        for (const key of madeOf(layer)) { const item = dot(key); item.dataset.made = key; dots.append(item); }
        button.append(image, element("span", "", layer.name), dots);
        button.title = layer.name + "（" + madeText(layer) + "）";
        button.onclick = () => select(view.selected === layer.id ? null : layer.id);
        show.innerHTML = eye;
        show.onclick = () => flip(layer);
        row.append(show, button); rows.set(layer.id, row); order.push(layer.id); block.append(row);
        row.oncontextmenu = event => layerMenu(event, layer, button);
      }
      groups.push({name, own, block, count, toggle});
      $(".lv-tree").append(block);
    }
    $(".lv-tree").append(Object.assign(element("p", "lv-empty", "没有找到符合的部件。"), {hidden: true}));
    const choices = $(".lv-made");
    for (const key of ["", ...Object.keys(MADE)]) {
      if (key && !layers.some(layer => madeOf(layer).includes(key))) continue;
      const button = element("button");
      if (key) { const item = dot(key); item.dataset.made = key; button.append(item); }
      button.append(key ? MADE[key][0] : "全部");
      button.setAttribute("aria-pressed", String(key === made));
      button.onclick = () => {
        made = key;
        for (const other of choices.children) other.setAttribute("aria-pressed", String(other === button));
        filter(); arrive();
      };
      choices.append(button);
    }
  }
  // Opened on the way to a row inside it, a folder does not make that row wait.
  function openAtOnce(block) {
    if (block.open) return;
    block.classList.add("is-instant"); block.open = true;
    requestAnimationFrame(() => requestAnimationFrame(() => block.classList.remove("is-instant")));
  }
  const matches = layer => (!made || madeOf(layer).includes(made)) && (!query || (layer.name + " " + layer.id + " " + layer.group).toLowerCase().includes(query));
  const shownCount = () => layers.filter(layer => layer.on).length;
  function filter() {
    let total = 0;
    for (const {own, block, count} of groups) {
      let found = 0;
      for (const layer of own) { const ok = matches(layer); rows.get(layer.id).hidden = !ok; found += ok; }
      block.hidden = !found; count.textContent = found; total += found;
      if (query && found) openAtOnce(block);
    }
    $(".lv-empty").hidden = total > 0;
    $(".lv-count").textContent = made || query ? `找到 ${total} 层` : `显示 ${shownCount()} / ${layers.length} 层`;
  }

  const arrive = () => Motion.cascade($(".lv-tree"), host.querySelectorAll(".lv-tree summary,.lv-tree details[open] .lv-row"));

  // The 内容 panel: the selected layer, or the picture when nothing is selected.
  function facts(entries) {
    const list = element("dl");
    for (const [name, value] of entries) if (value) { const pair = element("div"); pair.append(element("dt", "", name), element("dd", "", value)); list.append(pair); }
    return list;
  }
  let described = null;
  function card() {
    const box = $(".lv-card"), layer = view.selected && byId.get(view.selected);
    if (described !== view.selected) { described = view.selected; box.scrollTop = 0; Motion.enter(box); }
    if (!layer) {
      const uses = Object.keys(MADE).map(key => [MADE[key][0], layers.filter(item => madeOf(item).includes(key)).length]).filter(([, count]) => count);
      box.replaceChildren(element("h3", "", project.title), facts([["画布", W + " × " + H], ["图层", layers.length + " 层，" + groups.length + " 个文件夹"], ...uses.map(([name, count]) => [name, count + " 层"])]), element("p", "", "选择一个图层，即可查看它的制作方式。"));
      return;
    }
    const title = element("h3"), image = new Image();
    image.src = layer.thumb; image.alt = "";
    title.append(image, element("span", "", layer.name));
    const list = element("ol");
    for (const key of madeOf(layer)) {
      const item = element("li"), token = element("span", "token", MADE[key][0]);
      token.dataset.made = key;
      const seen = key === "original" && typeof layer.visible === "number" && layer.visible < .995 ? `此层有 ${Math.round(layer.visible * 100)}% 在原图中可见，其余是补全的被遮部分。` : MADE[key][1];
      item.append(token, element("span", "", seen)); list.append(item);
    }
    const base = layer.clip && byId.get(layer.clip);
    box.replaceChildren(title, facts([
      ["文件名", layer.id], ["文件夹", layer.group], ["大小", Math.round(layer.w) + " × " + Math.round(layer.h)], ["位置", Math.round(layer.x) + "，" + Math.round(layer.y)],
      ["混合", BLEND[layer.blend] ?? layer.blend], ["剪贴到", base?.name], ["动态", MOTION[layer.motion?.type]]
    ]), list);
    const buttons = element("div", "lv-open");
    for (const id of layer.drawings ?? []) {
      const drawing = drawings.get(id);
      if (!drawing) continue;
      const button = element("button", buttons.childElementCount ? "" : "primary", "查看绘画过程：" + drawing.title);
      button.onclick = () => openDrawing(id);
      buttons.append(button);
    }
    if (buttons.childElementCount) box.append(buttons);
  }

  function status() {
    const layer = view.selected && byId.get(view.selected);
    $(".lv-status").textContent = hovered ? "指向：" + hovered.name : layer ? "已选：" + layer.name : "";
  }
  const pressed = (name, on) => each(`[data-do=${name}]`, button => button.setAttribute("aria-pressed", String(on)));
  function sync() {
    for (const layer of layers) {
      const row = rows.get(layer.id), toggle = row?.firstElementChild;
      if (!row) continue;
      row.classList.toggle("is-off", !layer.on);
      row.classList.toggle("is-selected", view.selected === layer.id);
      toggle.setAttribute("aria-pressed", String(layer.on));
      toggle.ariaLabel = (layer.on ? "隐藏" : "显示") + layer.name;
    }
    for (const {name, own, toggle} of groups) {
      const on = own.some(layer => layer.on);
      toggle.setAttribute("aria-pressed", String(on));
      toggle.ariaLabel = (on ? "隐藏" : "显示") + name;
    }
    original.hidden = !view.compare;
    pressed("compare", view.compare); pressed("solo", view.solo); pressed("character", onlyCharacter);
    each("[data-tool]", button => button.setAttribute("aria-pressed", String(button.dataset.tool === view.tool)));
    each("[data-for]", item => { item.hidden = item.dataset.for !== view.tool; });
    if (stage.dataset.tool !== view.tool) { $(".tool-name").innerHTML = line(ICON[view.tool]); $(".tool-name").append(TOOLS[view.tool][0]); }
    $(".tool-hint").textContent = TOOLS[view.tool][2];
    stage.dataset.tool = view.tool;
    const layer = alone(), note = $(".lv-note");
    const words = view.compare ? "当前显示完整原图" : !layer ? "" :
      `单独查看：${layer.name}${wholeOf(layer)[2] !== 1 ? "（虚线内是画面范围）" : ""}${layer.blend === "screen" ? "（光层：叠加后黑色部分为透明）" : ""}`;
    note.hidden = !words;
    if (words) note.textContent = words; // a note on its way out keeps its words
    if (!view.selected && view.near) { view.near = false; view.panX = view.panY = 0; setZoom(1); }
    filter(); card(); status(); moveCamera(FULL); changeScene(); redraw();
  }

  // Small parts are brought closer, unless the zoom was set by hand.
  function comeNear(layer) {
    const zoom = Math.min(MAX, .6 * size.w / size.fit / layer.w, .6 * size.h / size.fit / layer.h);
    if (zoom <= 1.2 || wholeOf(layer)[2] !== 1) { view.panX = view.panY = 0; setZoom(1); }
    else { view.panX = layer.x + layer.w / 2 - W / 2; view.panY = layer.y + layer.h / 2 - H / 2; setZoom(zoom); }
    view.near = true;
  }
  function select(id, {near = true} = {}) {
    view.selected = id;
    view.compare = false; hovered = null;
    if (id && near && !view.explode && (view.near || view.zoom === 1)) comeNear(byId.get(id));
    sync();
    if (!id) return;
    const row = rows.get(id);
    openAtOnce(row.parentNode);
    row.scrollIntoView({block: "nearest", behavior: Motion.still ? "auto" : "smooth"});
  }
  function step(direction) {
    const list = order.filter(id => !rows.get(id).hidden);
    if (!list.length) return;
    const at = view.selected ? list.indexOf(view.selected) : direction > 0 ? -1 : 0;
    select(list[(at + direction + list.length) % list.length]);
  }

  // ---------- controls ----------
  const zoomInput = $("[data-in=zoom]"), explodeInput = $("[data-in=explode]");
  const fill = input => input.style.setProperty("--done", (input.value - input.min) / (input.max - input.min) * 100 + "%");
  const percent = $("output");
  function readout({k, zoom}, e) {
    const text = Math.round(k * 100) + "%";
    if (percent.textContent !== text) percent.textContent = text;
    zoomInput.value = Math.log2(zoom); explodeInput.value = e;
    fill(zoomInput); fill(explodeInput);
  }
  function setZoom(value, length = FULL) {
    view.zoom = clamp(value, MIN, MAX);
    if (view.zoom <= 1 && !view.explode) view.panX = view.panY = 0;
    moveCamera(length); redraw();
  }
  function zoomAt(factor, x = size.w / 2, y = size.h / 2, length = SHORT) {
    view.near = false;
    if (!length) hold();
    const before = goal(), px = (x - size.w / 2) / before.k, py = (y - size.h / 2) / before.k, next = clamp(view.zoom * factor, MIN, MAX), change = 1 - view.zoom / next;
    if (!view.explode) { view.panX = clamp(view.panX + px * change, -W / 2, W / 2); view.panY = clamp(view.panY + py * change, -H / 2, H / 2); }
    setZoom(next, length);
  }
  function setTool(tool) {
    if (view.tool === "explode" && tool !== "explode" && view.explode) setExplode(0);
    view.tool = tool;
    if (tool === "explode" && !view.explode) setExplode(.6);
    hovered = null; sync();
  }
  function setExplode(value, length = FULL * 1.4) {
    if (view.near || (value && !view.explode)) Object.assign(view, {near: false, panX: 0, panY: 0, zoom: 1});
    view.explode = value; view.compare = false;
    if (value) view.selected = null;
    pullApart(value, length);
    setZoom(view.zoom, length); sync();
  }
  let onlyCharacter = false;
  function setCharacter(on) {
    onlyCharacter = on;
    for (const layer of layers) layer.on = on ? characterGroups.has(layer.group) : !layer.hidden;
    view.selected = null; sync();
  }
  function setBackdrop(name) {
    stage.dataset.backdrop = name;
    each("[data-backdrop]", button => button.tagName === "BUTTON" && button.setAttribute("aria-pressed", String(button.dataset.backdrop === name)));
  }
  function save(source, name) {
    source.toBlob(blob => {
      const link = document.createElement("a"), url = URL.createObjectURL(blob);
      link.href = url; link.download = name + ".png"; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    }, "image/png");
  }
  function saveLayer() {
    const layer = byId.get(view.selected), sheet = document.createElement("canvas");
    sheet.width = layer.image.naturalWidth; sheet.height = layer.image.naturalHeight;
    sheet.getContext("2d").drawImage(layer.image, 0, 0);
    save(sheet, layer.id);
  }

  // Every command once: the buttons, the menus and the keys all come here.
  const COMMANDS = {
    previous: {label: "上一层", keys: "↑", run: () => step(-1)},
    next: {label: "下一层", keys: "↓", run: () => step(1)},
    solo: {label: "单独查看", keys: "S", checked: () => view.solo, run() { view.solo = !view.solo; setZoom(view.zoom); sync(); }},
    toggle: {label: "显示此层", checked: () => !!byId.get(view.selected)?.on, disabled: () => !view.selected, run: () => flip(byId.get(view.selected))},
    deselect: {label: "取消选择", keys: "Esc", disabled: () => !view.selected, run: () => select(null)},
    all: {label: "全部显示", run: () => setCharacter(false)},
    character: {label: "只看人物", checked: () => onlyCharacter, run: () => setCharacter(!onlyCharacter)},
    compare: {label: "对比原图", keys: "C", checked: () => view.compare, disabled: () => !project.orig, run() {
      view.compare = !view.compare;
      if (view.compare && view.explode) { view.tool = "pick"; setExplode(0); view.compare = true; }
      sync();
    }},
    explode: {label: "分层展开", keys: "E", checked: () => view.explode > 0, run: () => setTool(view.explode ? "pick" : "explode")},
    flat: {label: "收起", run: () => setTool("pick")},
    fit: {label: "适应画面", keys: "F", run() { Object.assign(view, {near: false, panX: 0, panY: 0}); setZoom(1); }},
    zoomIn: {label: "放大", keys: "+", run: () => zoomAt(1.25)},
    zoomOut: {label: "缩小", keys: "-", run: () => zoomAt(.8)},
    checker: {label: "格子", radio: true, checked: () => stage.dataset.backdrop === "checker", run: () => setBackdrop("checker")},
    white: {label: "白", radio: true, checked: () => stage.dataset.backdrop === "white", run: () => setBackdrop("white")},
    dark: {label: "深", radio: true, checked: () => stage.dataset.backdrop === "dark", run: () => setBackdrop("dark")},
    saveLayer: {label: "将此层保存为 PNG", disabled: () => !view.selected, run: saveLayer},
    saveView: {label: "将当前画面保存为 PNG", run() { settle(); save(canvas, project.title); }}
  };
  function command(name) {
    const {label, keys, radio, checked, disabled, run} = COMMANDS[name];
    return {label, keys, radio, run, checked: checked?.(), disabled: disabled?.() ?? false};
  }
  each("[data-do]", button => { button.onclick = COMMANDS[button.dataset.do].run; });
  each("[data-tool]", button => { if (button.tagName === "BUTTON") button.onclick = () => setTool(button.dataset.tool); });
  each("button[data-backdrop]", button => { button.onclick = () => setBackdrop(button.dataset.backdrop); });
  if (!project.orig) each("[data-do=compare]", button => { button.disabled = true; });
  zoomInput.oninput = () => { const value = 2 ** zoomInput.value; view.near = false; hold(); setZoom(value, 0); };
  explodeInput.oninput = () => setExplode(+explodeInput.value, 0);
  $("input[type=search]").oninput = event => { query = event.target.value.trim().toLowerCase(); filter(); };
  each(".strip-title", button => {
    button.onclick = () => {
      const open = button.getAttribute("aria-expanded") !== "true";
      button.setAttribute("aria-expanded", String(open));
      Motion.reflow($(".wb-side"), () => button.closest(".panel").classList.toggle("is-folded", !open));
    };
  });

  let drag = null, looking = 0;
  const local = event => { const box = stage.getBoundingClientRect(); return [event.clientX - box.left, event.clientY - box.top]; };
  canvas.onpointerdown = event => {
    if (event.button) return;
    drag = {x: event.clientX, y: event.clientY, moved: false}; canvas.setPointerCapture(event.pointerId);
  };
  canvas.onpointerup = event => {
    const click = drag && !drag.moved;
    drag = null; stage.classList.remove("is-dragging");
    if (!click || view.compare) return;
    const [x, y] = local(event);
    if (view.tool === "zoom") zoomAt(event.altKey ? 1 / 1.6 : 1.6, x, y);
    else if (view.tool === "pick") {
      if (alone()) return select(null);
      const found = layerAt(x, y);
      select(found && found.id !== view.selected ? found.id : null, {near: false}); // the picture stays under the pointer
    }
  };
  canvas.onpointercancel = () => { drag = null; stage.classList.remove("is-dragging"); };
  canvas.onpointerleave = () => { if (hovered) { hovered = null; status(); redraw(); } };
  canvas.onpointermove = event => {
    if (!drag) {
      if (view.tool !== "pick" || view.compare || alone() || event.pointerType === "touch") return;
      const [x, y] = local(event);
      cancelAnimationFrame(looking);
      looking = requestAnimationFrame(() => {
        const found = layerAt(x, y);
        if (found === hovered) return;
        hovered = found; status(); marks(camera());
      });
      return;
    }
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    if (!drag.moved) hold();
    drag = {x: event.clientX, y: event.clientY, moved: true}; view.near = false; stage.classList.add("is-dragging");
    if (view.explode) { view.turnY = clamp(view.turnY + dx * .006, -1.35, 1.35); view.turnX = clamp(view.turnX - dy * .004, -.9, .9); }
    else { const {k} = camera(); view.panX = clamp(view.panX - dx / k, -W / 2, W / 2); view.panY = clamp(view.panY - dy / k, -H / 2, H / 2); moveCamera(); }
    redraw();
  };
  canvas.addEventListener("wheel", event => {
    event.preventDefault();
    zoomAt(Math.exp(-event.deltaY * .0018), ...local(event), 0);
  }, {passive: false});
  const map = $(".lv-map");
  const travel = event => {
    const box = map.getBoundingClientRect();
    if (view.explode || view.zoom <= 1) return;
    view.near = false; hold();
    view.panX = clamp((event.clientX - box.left) / box.width * W, 0, W) - W / 2; view.panY = clamp((event.clientY - box.top) / box.height * H, 0, H) - H / 2;
    moveCamera(SHORT); redraw();
  };
  map.onpointerdown = event => { map.setPointerCapture(event.pointerId); travel(event); };
  map.onpointermove = event => { if (map.hasPointerCapture(event.pointerId)) travel(event); };

  const KEYS = {ArrowDown: "next", ArrowUp: "previous", s: "solo", c: "compare", f: "fit", "+": "zoomIn", "=": "zoomIn", "-": "zoomOut"};
  const TOOL_KEYS = {v: "pick", h: "pan", z: "zoom", e: "explode"};
  function key(event) {
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.target.matches?.("input[type=search]")) {
      if (event.key === "Escape") event.target.blur();
      return;
    }
    if (event.target.matches?.("input") && event.key.startsWith("Arrow")) return;
    const name = event.key.length === 1 ? event.key.toLowerCase() : event.key;
    if (KEYS[name]) { const item = command(KEYS[name]); if (!item.disabled) item.run(); }
    else if (TOOL_KEYS[name]) setTool(TOOL_KEYS[name]);
    else if (name === "Escape") { if (view.compare) { view.compare = false; sync(); } else if (view.explode) setTool("pick"); else select(null); }
    else return;
    event.preventDefault();
  }
  const panels = () => [...host.querySelectorAll(".wb-side .panel")].map(item => ({
    label: item.getAttribute("aria-label"), checked: !item.hidden, run: () => Motion.reflow($(".wb-side"), () => { item.hidden = !item.hidden; })
  }));

  // ---------- start ----------
  setBackdrop("checker");
  new ResizeObserver(resize).observe(stage);
  setZoom(1, 0);
  // The first showing: the stack of layers fades in and closes into the picture.
  function assemble() {
    const open = .4, length = 1400, end = goal();
    pullApart(open, 0); pullApart(0, length);
    cameraFrom = {...end, k: end.k * (1 - .46 * open)}; cameraTo = end;
    travelled.snap(0); travelled.aim(1, length);
    leaving = {only: null, on: [], key: ""}; fade.snap(0); fade.aim(1, FULL);
    arrive(); redraw();
  }
  Promise.all(layers.map(layer => new Promise((done, failed) => {
    const image = new Image();
    image.onload = () => { layer.texture = texture(image); layer.image = image; done(); };
    image.onerror = () => failed(Error(`“${layer.name}”加载失败，请重新生成 data/project.js。`));
    image.src = layer.src;
  }))).then(() => { buildList(); resize(); sync(); loading.hidden = true; if (!host.inert && !Motion.still) assemble(); }).catch(error => fail(error.message));

  return {key, resize, view, sync, select, command, panels};
}
