"use strict";
/* 界面：向本机服务读写 Zipzi 里打开的文件。真实数值只存在 Zipzi，这里不另存一份。 */
(() => {
  const $ = id => document.getElementById(id), FPS = 20, MAX_FRAMES = 240;
  const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
  const PHYSICS = [
    { k: "strength", name: "回弹力", lo: 0, hi: 150, step: .1, rel: "scale" }, { k: "damping", name: "阻尼", lo: 0, hi: 1, step: .005, rel: "add" },
    { k: "inertia", name: "惯性", lo: 0, hi: 1, step: .01, rel: "add" }, { k: "mix", name: "物理强度", lo: 0, hi: 1, step: .01, rel: "add" },
    { k: "mass", name: "质量", lo: 0, hi: 5, step: .05, rel: "scale" }, { k: "wind", name: "风", lo: -50, hi: 50, step: .5, rel: "add", wide: 50 }, { k: "gravity", name: "重力", lo: -50, hi: 50, step: .5, rel: "add", wide: 50 }];
  const SETUP = [
    { k: "rotation", name: "旋转", around: 45, step: .5, rel: "add", wide: 45 }, { k: "x", name: "位置 X", around: 200, step: 1, rel: "add", wide: 200 }, { k: "y", name: "位置 Y", around: 200, step: 1, rel: "add", wide: 200 },
    { k: "scale_x", name: "长度缩放", around: .5, step: .01, rel: "scale" }, { k: "scale_y", name: "粗细缩放", around: .5, step: .01, rel: "scale" }];
  let view, M = null, now = null, before = null, session = null, busy = false, lost = false, picked = new Set(), anchor = -1, phys = {};
  let at = 0, playing = !matchMedia("(prefers-reduced-motion: reduce)").matches, rate = 1, wipe = .5, compare = false, skeleton = false, dirty = true;
  const cam = { x: 0, y: 0, z: 1 };

  // ---- 服务 ----
  async function api(path, body) {
    let r; try { r = await fetch("/api/" + path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}); }
    catch { throw Object.assign(Error("本机服务没有回应。请确认启动它的终端窗口还开着。"), { code: "OFFLINE" }); }
    const data = await r.json().catch(() => null);
    if (!r.ok || !data) throw Object.assign(Error(data?.error?.message || "本机服务出错，请重新启动后再试。"), { code: data?.error?.code });
    return data;
  }
  const query = o => "?" + new URLSearchParams(o), same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const say = (text = "") => { $("note").textContent = text; $("note").hidden = !text; };
  const cover = (text = "") => { $("cover").textContent = text; $("cover").hidden = !text; };
  const work = (text = "") => { busy = !!text; $("busy").textContent = text; $("busy").hidden = !text; controls(); };
  function controls() {
    $("undo").disabled = busy || lost || !M?.undo; $("redo").disabled = busy || lost || !M?.redo; $("save").disabled = busy || lost || !M;
    for (const id of ["file", "motion", "start", "seconds"]) $(id).disabled = busy || lost || !M;
    $("compare").disabled = !before; for (const e of $("values").querySelectorAll("input")) e.disabled = busy || lost;
  }
  const clipFrames = () => { const n = Math.round(Math.max(1, Math.min(MAX_FRAMES / FPS, +$("seconds").value || 6)) * FPS) / FPS; return { motion: $("motion").value, start: Math.max(0, +$("start").value || 0), seconds: n, fps: FPS }; };

  async function readModel() {
    const old = M; M = await api("model" + query({ session })); phys = {};
    for (const c of M.constraints) if (c.kind === "physics") (phys[c.bones[0]] ??= []).push(c);
    if (!old || !same(old.view, M.view)) fit();
    view.setModel(M);
  }
  async function readPose(keep) {
    const p = view.load(await api("pose", { session, version: M.version, ...clipFrames() }));
    if (keep && now) { if (!before) before = now; else view.free(now); } else { view.free(now); view.free(before); before = null; setCompare(false); }
    now = p; $("seek").max = p.frames - 1; at = Math.min(at, p.frames - 1); dirty = true;
  }
  async function readTextures() {
    view.clearTextures(); const ids = [...new Set(M.meshes.map(m => m.tex))]; let next = 0, done = 0, failed = 0;
    await Promise.all(Array.from({ length: 6 }, async () => {
      while (next < ids.length) { const id = ids[next++];
        for (let n = 0; ; n++) try { const r = await fetch("/api/texture" + query({ session, id })); if (!r.ok) throw 0; await view.addTexture(id, await r.blob()); break; } catch { if (n === 2) { failed++; break; } }
        cover(`正在读取图片 ${++done} / ${ids.length}`); }
    }));
    if (failed) say(`有 ${failed} 张图片读取失败，画面会缺少部件。请重新载入页面。`);
  }
  async function open(id) {
    session = id; picked.clear(); anchor = -1; say(); cover("正在读取文件…"); work("正在读取…");
    try {
      if (M?.session !== id) M = null;
      await readModel(); labels(); list(); values();
      const s = $("motion"); s.replaceChildren(...M.motions.map(m => el("option", { value: m.id, textContent: m.name })));
      const first = M.motions.find(m => m.name.includes("待机")) || M.motions.reduce((a, b) => b.duration > a.duration ? b : a, M.motions[0]);
      if (!first) throw Error("这个文件没有动作，暂时无法预览。"); s.value = first.id;
      await readTextures(); cover("正在计算动作…"); await readPose(false); cover(); if (M.warnings.length) say(M.warnings.join(" "));
    } catch (e) { cover(e.message); } finally { work(); }
  }
  function labels() { document.title = `${name(M.path)} · 骨架预览`; const o = [...$("file").options].find(o => o.value === session); if (o) o.textContent = name(M.path) + (M.dirty ? " •" : ""); }
  const name = p => (p || "未保存的文件").split("/").pop();

  // 修改之后（或 Zipzi 里有人修改之后）重新读取数值和动作
  async function refresh(keep = true) { const y = $("values").scrollTop; await readModel(); labels(); list(); values(); $("values").scrollTop = y; await readPose(keep); }
  async function change(text, call) {
    if (busy) return; const focus = document.activeElement?.dataset?.key; say(); work(text);
    try { const r = await call(); if (r && r.changed && !r.changed.length) { values(); return; } await refresh(); }
    catch (e) {
      if (e.code === "STALE") { try { await refresh(); say("Zipzi 里刚有别的修改，已重新读取。请再调一次。"); } catch (x) { say(x.message); } } else { values(); say(e.message); }
    } finally { work(); if (focus) $("values").querySelector(`[data-key="${focus}"]`)?.focus(); }
  }
  async function poll() {
    try {
      if (!busy && !document.hidden) {
        const s = await api("status"); if (busy) return;
        if (!s.sessions.length) { lost = true; cover(s.running ? "Zipzi 里没有打开文件。打开后这里会自动显示。" : "Zipzi 没有打开。请打开 Zipzi 和要调整的文件，这里会自动连接。"); controls(); return; }
        const f = $("file"); if (!same([...f.options].map(o => o.value), s.sessions.map(x => x.session))) f.replaceChildren(...s.sessions.map(x => el("option", { value: x.session, textContent: name(x.path) })));
        for (const o of f.options) { const x = s.sessions.find(x => x.session === o.value); o.textContent = name(x.path) + (x.dirty ? " •" : ""); o.title = x.path || ""; }
        const mine = s.sessions.find(x => x.session === session), was = lost; lost = false;
        if (!mine) { f.value = s.sessions[0].session; await open(f.value); }
        else { f.value = session; if (was) { cover(); controls(); } if (M) { M.path = mine.path; M.dirty = mine.dirty; } if (M && now && !same(mine.version, M.version)) await change("Zipzi 里有新的修改，正在更新…", async () => null); }
      }
    } catch (e) { lost = true; cover(e.message); controls(); } finally { setTimeout(poll, 2000); }
  }

  // ---- 骨骼列表 ----
  function list() {
    const q = $("find").value.trim(), only = $("onlyPhys").checked, depth = {}, rows = [];
    M.bones.forEach((b, i) => {
      depth[b.id] = b.parent == null ? 0 : (depth[b.parent] ?? 0) + 1; if ((q && !b.name.includes(q)) || (only && !phys[b.id])) return;
      const r = el("div", { className: "bone" + (phys[b.id] ? " phys" : "") }, el("span", { textContent: b.name, title: b.name }));
      r.dataset.i = i; r.setAttribute("role", "option"); r.setAttribute("aria-selected", picked.has(b.id)); r.style.paddingLeft = 8 + (q || only ? 0 : Math.min(depth[b.id], 8) * 10) + "px"; rows.push(r);
    });
    const y = $("bones").scrollTop; $("bones").replaceChildren(...(rows.length ? rows : [el("p", { className: "dim empty", textContent: "没有符合的骨骼" })])); $("bones").scrollTop = y;
    $("boneCount").textContent = rows.length === M.bones.length ? rows.length : `${rows.length} / ${M.bones.length}`; $("pickAll").disabled = !rows.length; $("pickAll").textContent = q || only ? "全选结果" : "全选";
  }
  const shown = () => [...$("bones").querySelectorAll(".bone")].map(r => +r.dataset.i);
  function pick(i, { add = false, range = false, show = false } = {}) {
    if (range && anchor >= 0) { const s = shown(), a = s.indexOf(anchor), b = s.indexOf(i); if (a >= 0 && b >= 0) { if (!add) picked.clear(); s.slice(Math.min(a, b), Math.max(a, b) + 1).forEach(j => picked.add(M.bones[j].id)); } }
    else { const id = M.bones[i]?.id; if (!add) picked.clear(); if (id) { if (add && picked.has(id)) picked.delete(id); else picked.add(id); anchor = i; } }
    marks(); if (show) $("bones").querySelector(`[data-i="${i}"]`)?.scrollIntoView({ block: "nearest" });
  }
  function marks() { for (const r of $("bones").querySelectorAll(".bone")) r.setAttribute("aria-selected", picked.has(M.bones[+r.dataset.i].id)); values(); dirty = true; }

  // ---- 数值 ----
  const trim = x => +(+x).toFixed(3);
  function row(f, items, get, send, group) {
    const vals = items.map(get), lo = Math.min(...vals), hi = Math.max(...vals), mixed = hi - lo > 1e-4, key = group + f.k;
    const slider = el("input", { type: "range" }), box = el("input", { type: "number", step: f.step }); slider.dataset.key = key; box.dataset.key = key + "#"; slider.setAttribute("aria-label", f.name); box.setAttribute("aria-label", f.name + "数值");
    const out = [el("span", { textContent: f.name }), slider, box];
    if (!mixed) {
      const v = trim(vals[0]), a = f.around ? v - f.around : Math.min(f.lo, v), b = f.around ? v + f.around : Math.max(f.hi, v); Object.assign(slider, { min: trim(a), max: trim(b), step: "any" }); slider.value = v; box.value = v;
      slider.oninput = () => { box.value = Math.round(slider.value / f.step) * f.step === 0 ? 0 : trim(Math.round(slider.value / f.step) * f.step); }; slider.onchange = () => send({ set: { [f.k]: +box.value } });
    } else {
      // 几根骨骼的数值不同：滑杆一起增减，保留彼此的差别；输入数字则全部改成同一个值
      const tip = el("small", { textContent: `现在 ${trim(lo)} 到 ${trim(hi)}` }), scale = f.rel === "scale", w = scale ? 2 : f.wide || .5; Object.assign(slider, { min: -w, max: w, step: "any" }); slider.value = 0; box.placeholder = "不同"; out.push(tip);
      const amount = () => scale ? trim(2 ** slider.value) : Math.round(slider.value / f.step) * f.step;
      slider.oninput = () => { const d = amount(); tip.textContent = scale ? `全部 × ${d.toFixed(2)}` : `全部 ${d < 0 ? "−" : "+"} ${trim(Math.abs(d))}`; };
      slider.onchange = () => { const d = amount(); if (scale ? d !== 1 : d !== 0) send(scale ? { scale: { [f.k]: d } } : bounded(f, items, get, d)); };
    }
    box.onchange = () => {
      if (box.value === "" || !Number.isFinite(+box.value)) return values();
      const v = Math.max(f.lo === 0 ? 0 : -Infinity, Math.min(f.lo === 0 && f.hi === 1 ? 1 : Infinity, +box.value)); box.value = v; send({ set: { [f.k]: v } });
    };
    return el("div", { className: "row" }, ...out);
  }
  // 0 到 1 的数值一起增减时，到顶或到底的停在边界，不让整批修改失败
  const bounded = (f, items, get, d) => f.lo === 0 && f.hi === 1 ? { each: items.map(x => ({ name: x.name, set: { [f.k]: trim(Math.max(0, Math.min(1, get(x) + d))) } })) } : { add: { [f.k]: d } };
  const pack = (items, e) => e.each ? e.each.map(x => ({ names: [x.name], set: x.set })) : [{ names: items.map(x => x.name), ...e }];
  function values() {
    const box = $("values"); box.replaceChildren(); if (!M) return; const bones = M.bones.filter(b => picked.has(b.id)), cons = bones.flatMap(b => phys[b.id] || []);
    $("picked").textContent = !bones.length ? "未选骨骼" : bones.length === 1 ? bones[0].name : `${bones.length} 根骨骼`;
    if (!bones.length) { box.append(el("p", { className: "dim", textContent: "在画面或左侧列表中点选骨骼来调整。按住 ⌘ 或 Shift 可以选多根；搜索“长发”再按“全选结果”，可以一起调整整束头发。" })); return; }
    const edit = (body, what) => change("正在更新…", () => api("edit", { session, version: M.version, label: "骨架预览：" + what, constraints: [], bones: [], ...body }));
    box.append(el("h3", { textContent: cons.length && cons.length !== bones.length ? `物理（${cons.length} 根有物理）` : "物理" }));
    if (cons.length) for (const f of PHYSICS) { if (cons.every(c => f.k in c.setup)) box.append(row(f, cons, c => c.setup[f.k], e => edit({ constraints: pack(cons, e) }, f.name), "p-")); }
    else box.append(el("p", { className: "dim", textContent: "没有物理，由动作或上层骨骼带动。" }));
    if (cons.length) box.append(el("p", { className: "dim", textContent: "回弹力越小、阻尼越大，摆得越久越宽。" }));
    box.append(el("h3", { textContent: "骨骼初始位置" })); for (const f of SETUP) box.append(row(f, bones, b => b.setup[f.k], e => edit({ bones: pack(bones, e) }, f.name), "b-"));
    controls();
  }

  // ---- 画面 ----
  function fit() { if (!M) return; const [a, b, c, d] = M.view; Object.assign(cam, { x: (a + c) / 2, y: (b + d) / 2, z: 1 }); dirty = true; }
  function setCompare(on) { compare = on && !!before; $("compare").setAttribute("aria-pressed", compare); dirty = true; }
  function setPlay(on) { playing = on; $("play").setAttribute("aria-label", on ? "暂停" : "播放"); $("play").innerHTML = on ? '<svg viewBox="0 0 16 16"><path d="M4 3h3v10H4zM9 3h3v10H9z"/></svg>' : '<svg viewBox="0 0 16 16"><path d="M4.5 2.500v11l9-5.500z"/></svg>'; }
  function render() {
    view.clear(); const split = compare && before, c = view.c, cut = Math.round(c.width * wipe);
    if (split) { view.paint(before, Math.min(at, before.frames - 1), cam, 0, cut); view.paint(now, at, cam, cut, c.width); } else view.paint(now, at, cam, 0, c.width);
    const x = view.ov.getContext("2d"), d = c.width / c.clientWidth; x.clearRect(0, 0, c.width, c.height);
    if (skeleton || picked.size) M.bones.forEach((b, i) => {
      const on = picked.has(b.id); if (!skeleton && !on) return; const q = view.bone(now, at, i, M.bones.length), p0 = view.toScreen(cam, q[0], q[1]), p1 = view.toScreen(cam, q[2], q[3]);
      x.lineWidth = (on ? 3 : 1.5) * d; x.strokeStyle = x.fillStyle = on ? "#FFD166" : phys[b.id] ? "#6CC5FF" : "#FFFFFF80"; x.beginPath(); x.moveTo(...p0); x.lineTo(...p1); x.stroke(); x.beginPath(); x.arc(...p0, (on ? 4.5 : 2.5) * d, 0, 7); x.fill();
    });
    $("wipe").hidden = !split; $("wipe").style.left = wipe * 100 + "%"; $("seek").value = at; $("time").textContent = `${(at / now.fps).toFixed(1)} / ${(now.frames / now.fps).toFixed(1)} 秒`;
  }
  let last = 0;
  function tick(t) { const dt = Math.min(.1, (t - last) / 1000); last = t; if (now && M) { if (playing) { at = (at + dt * now.fps * rate) % Math.max(1, now.frames - 1); dirty = true; } if (dirty) { dirty = false; render(); } } requestAnimationFrame(tick); }

  function wire() {
    const toggle = (id, f) => { $(id).onclick = () => { const on = $(id).getAttribute("aria-pressed") !== "true"; $(id).setAttribute("aria-pressed", on); f(on); dirty = true; }; };
    toggle("compare", setCompare); toggle("showBones", on => { skeleton = on; }); $("fit").onclick = fit; $("play").onclick = () => setPlay(!playing);
    $("seek").oninput = e => { at = +e.target.value; setPlay(false); dirty = true; };
    $("speed").onclick = e => { const b = e.target.closest("button"); if (b) { rate = +b.dataset.v; for (const x of $("speed").children) x.setAttribute("aria-pressed", x === b); } };
    $("file").onchange = e => open(e.target.value);
    for (const id of ["motion", "start", "seconds"]) $(id).onchange = async () => { say(); work("正在计算动作…"); at = 0; try { await readPose(false); } catch (e) { say(e.message); } finally { work(); } };
    $("undo").onclick = () => change("正在撤销…", () => api("undo", { session, version: M.version })); $("redo").onclick = () => change("正在重做…", () => api("redo", { session, version: M.version }));
    $("find").oninput = $("onlyPhys").onchange = () => M && list(); $("pickAll").onclick = () => { picked = new Set(shown().map(i => M.bones[i].id)); marks(); };
    $("bones").onclick = e => { const r = e.target.closest(".bone"); if (r) pick(+r.dataset.i, { add: e.metaKey || e.ctrlKey, range: e.shiftKey }); };
    $("bones").onkeydown = e => { const d = { ArrowDown: 1, ArrowUp: -1 }[e.key]; if (!d) return; e.preventDefault(); const s = shown(), j = s.indexOf(anchor), i = s[Math.max(0, Math.min(s.length - 1, j + d))]; if (i != null) pick(i, { show: true }); };
    $("save").onclick = () => { const p = M.path || ""; $("savePath").value = p.replace(/(_改\d+)?\.zipzi$/, (_, n) => `_改${n ? +n.slice(2) + 1 : 1}.zipzi`); $("saveError").hidden = true; $("saveDialog").showModal(); $("savePath").focus(); };
    $("saveCancel").onclick = () => $("saveDialog").close();
    $("saveDialog").querySelector("form").onsubmit = async e => {
      e.preventDefault(); if (busy) return; $("saveOk").disabled = true; work("正在保存…");
      try { const r = await api("save-as", { session, version: M.version, path: $("savePath").value.trim() }); $("saveDialog").close(); await refresh(); say(`已另存为 ${name(r.path || M.path)}，Zipzi 现在打开的是新文件。`); }
      catch (x) { $("saveError").textContent = x.message; $("saveError").hidden = false; } finally { $("saveOk").disabled = false; work(); }
    };
    const st = $("stage"), w = $("wipe"), point = e => { const r = st.getBoundingClientRect(), k = view.c.width / r.width; return [(e.clientX - r.left) * k, (e.clientY - r.top) * k]; };
    const setWipe = x => { wipe = Math.max(.02, Math.min(.98, x)); w.setAttribute("aria-valuenow", Math.round(wipe * 100)); dirty = true; };
    w.onpointerdown = e => { e.stopPropagation(); w.setPointerCapture(e.pointerId); }; w.onpointermove = e => { if (w.hasPointerCapture(e.pointerId)) setWipe(point(e)[0] / view.c.width); }; w.onpointerup = e => e.stopPropagation();
    w.onkeydown = e => { const d = { ArrowLeft: -.02, ArrowRight: .02 }[e.key]; if (d) { e.preventDefault(); setWipe(wipe + d); } };
    let drag = null;
    st.onpointerdown = e => { if (e.button || !now) return; drag = [e.clientX, e.clientY, cam.x, cam.y, false]; st.setPointerCapture(e.pointerId); };
    st.onpointermove = e => { if (!drag) return; const dx = e.clientX - drag[0], dy = e.clientY - drag[1]; if (Math.hypot(dx, dy) > 4) drag[4] = true; if (drag[4]) { const k = view.c.width / st.clientWidth / view.scale(cam); cam.x = drag[2] - dx * k; cam.y = drag[3] + dy * k; dirty = true; } };
    st.onpointercancel = () => { drag = null; };
    st.onpointerup = e => {
      const d = drag; drag = null; if (!d || d[4]) return; const [px, py] = point(e), lim = 16 * view.c.width / st.clientWidth; let best = -1, min = lim;
      M.bones.forEach((b, i) => { const q = view.bone(now, at, i, M.bones.length), [ax, ay] = view.toScreen(cam, q[0], q[1]), [bx, by] = view.toScreen(cam, q[2], q[3]), dx = bx - ax, dy = by - ay, t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy || 1))), z = Math.hypot(px - ax - dx * t, py - ay - dy * t) + (phys[b.id] ? 0 : 3); if (z < min) { min = z; best = i; } });
      pick(best, { add: (e.metaKey || e.ctrlKey || e.shiftKey) && best >= 0, show: true });
    };
    st.addEventListener("wheel", e => { if (!now) return; e.preventDefault(); const [px, py] = point(e), c = view.c, s = view.scale(cam), mx = cam.x + (px - c.width / 2) / s, my = cam.y - (py - c.height / 2) / s; cam.z = Math.max(.5, Math.min(16, cam.z * Math.exp(-e.deltaY * .0015))); const n = view.scale(cam); cam.x = mx - (px - c.width / 2) / n; cam.y = my + (py - c.height / 2) / n; dirty = true; }, { passive: false });
    addEventListener("keydown", e => { if (e.key === " " && !/^(INPUT|BUTTON|SELECT)$/.test(e.target.tagName)) { e.preventDefault(); setPlay(!playing); } });
    new ResizeObserver(() => { view.size(); dirty = true; }).observe(st);
  }
  try { view = new RigView($("gl"), $("ov")); wire(); view.size(); setPlay(playing); controls(); requestAnimationFrame(t => { last = t; tick(t); }); poll(); } catch (e) { cover("无法显示：" + e.message); }
})();
