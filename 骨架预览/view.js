"use strict";
/* 画面：播放 Zipzi 算好的网格。不计算物理，只在相邻两格之间补间。 */
class RigView {
  constructor(canvas, overlay) {
    this.c = canvas; this.ov = overlay; this.slots = {}; this.tex = new Map(); this.meshes = [];
    const gl = this.gl = canvas.getContext("webgl2", { antialias: true, stencil: true, alpha: false });
    if (!gl) throw Error("这个浏览器不支持 WebGL 2。");
    const sh = (t, s) => { const o = gl.createShader(t); gl.shaderSource(o, s); gl.compileShader(o); return o; }, p = gl.createProgram();
    gl.attachShader(p, sh(gl.VERTEX_SHADER, "#version 300 es\nin vec2 a,b,uv;uniform vec2 s,o;uniform float k;out vec2 t;void main(){t=uv;gl_Position=vec4(mix(a,b,k)*s+o,0,1);}"));
    gl.attachShader(p, sh(gl.FRAGMENT_SHADER, "#version 300 es\nprecision highp float;in vec2 t;uniform sampler2D m;uniform float alpha;out vec4 c;void main(){c=texture(m,t)*alpha;}"));
    ["a", "b", "uv"].forEach((n, i) => gl.bindAttribLocation(p, i, n)); gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw Error(gl.getProgramInfoLog(p) || "画面初始化失败。");
    this.u = Object.fromEntries(["s", "o", "k", "alpha"].map(n => [n, gl.getUniformLocation(p, n)]));
    gl.useProgram(p); gl.enable(gl.BLEND);
  }
  static bytes(s) { return Uint8Array.from(atob(s), c => c.charCodeAt(0)); }
  static as(T, s) { return new T(RigView.bytes(s).buffer); }
  buffer(data, type = this.gl.ARRAY_BUFFER) { const b = this.gl.createBuffer(); this.gl.bindBuffer(type, b); this.gl.bufferData(type, data, this.gl.STATIC_DRAW); return b; }

  setModel(model) {
    const gl = this.gl;
    for (const m of this.meshes) { gl.deleteBuffer(m.uvb); gl.deleteBuffer(m.ib); }
    this.view = model.view;
    this.meshes = model.meshes.map(m => { const uv = RigView.as(Float32Array, m.uv), idx = RigView.as(Uint16Array, m.idx); return { tex: m.tex, screen: m.blend === "screen", count: uv.length / 2, n: idx.length, uvb: this.buffer(uv), ib: this.buffer(idx, gl.ELEMENT_ARRAY_BUFFER) }; });
  }
  async addTexture(id, blob) {
    // 不用 Image.decode()：页面在后台时它会一直等待
    const img = await createImageBitmap(blob, { premultiplyAlpha: "premultiply", colorSpaceConversion: "none" }), gl = this.gl, t = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, t); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img); gl.generateMipmap(gl.TEXTURE_2D); img.close();
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
    for (const k of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE);
    this.tex.set(id, t);
  }
  clearTextures() { for (const t of this.tex.values()) this.gl.deleteTexture(t); this.tex.clear(); }

  load(pose) {
    const raw = RigView.as(Int16Array, pose.pos), clipOf = {};
    const p = { frames: pose.frames, fps: pose.fps, scale: pose.scale, order: pose.order, alpha: RigView.bytes(pose.alpha), bones: RigView.as(Float32Array, pose.bones), pos: this.buffer(raw), clipOf,
      clips: pose.clips.map((c, i) => { c.d.forEach(d => { clipOf[d] = i; }); return { inv: c.inv, n: c.n, buf: this.buffer(RigView.as(Float32Array, c.p)) }; }) };
    // 飘落的花瓣会跳回起点，跳动太大的两格之间不补间
    p.sets = pose.sets.map(([off, n], i) => ({ off, still: n === 1, jump: n === 1 ? null : Uint8Array.from({ length: n - 1 }, (_, f) => { const a = off + f * this.meshes[i].count * 2, b = a + this.meshes[i].count * 2; return Math.hypot(raw[a] - raw[b], raw[a + 1] - raw[b + 1]) > 500 * pose.scale ? 1 : 0; }) }));
    return p;
  }
  free(p) { if (!p) return; this.gl.deleteBuffer(p.pos); p.clips.forEach(c => this.gl.deleteBuffer(c.buf)); }

  size() {
    const r = this.c.parentElement.getBoundingClientRect(), d = Math.min(devicePixelRatio || 1, 2), w = Math.max(1, Math.round(r.width * d)), h = Math.max(1, Math.round(r.height * d));
    for (const c of [this.c, this.ov]) if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
  }
  scale(cam) { const [x0, y0, x1, y1] = this.view; return Math.min(this.c.width / (x1 - x0), this.c.height / (y1 - y0)) * cam.z; }
  toScreen(cam, x, y) { const s = this.scale(cam); return [this.c.width / 2 + (x - cam.x) * s, this.c.height / 2 - (y - cam.y) * s]; }
  static span(p, at) { const f = Math.max(0, Math.min(Math.floor(at), p.frames - 1)); return [f, Math.min(f + 1, p.frames - 1), at - f]; }

  clear() { const gl = this.gl; gl.viewport(0, 0, this.c.width, this.c.height); gl.disable(gl.SCISSOR_TEST); gl.clearColor(.0706, .0706, .0784, 1); gl.clear(gl.COLOR_BUFFER_BIT); }
  paint(p, at, cam, x0, x1) {
    const gl = this.gl, c = this.c, u = this.u, s = this.scale(cam), [f, g, k] = RigView.span(p, at);
    // 只画画布范围，和 Zipzi 导出的画面一致
    const [vx0, vy0] = this.toScreen(cam, this.view[0], this.view[3]), [vx1, vy1] = this.toScreen(cam, this.view[2], this.view[1]);
    const l = Math.max(x0, Math.round(vx0)), r = Math.min(x1, Math.round(vx1)), t = Math.max(0, Math.round(vy0)), b = Math.min(c.height, Math.round(vy1));
    if (r <= l || b <= t) return;
    gl.enable(gl.SCISSOR_TEST); gl.scissor(l, c.height - b, r - l, b - t);
    const sx = 2 * s / c.width, sy = 2 * s / c.height, ox = -cam.x * sx, oy = -cam.y * sy;
    let order = p.order[0][1], active = -1; for (const [from, list] of p.order) if (from <= f) order = list;
    for (const i of order) {
      const a = p.alpha[f * this.meshes.length + i], m = this.meshes[i], tex = this.tex.get(m.tex); if (!a || !tex) continue;
      const set = p.sets[i], ci = p.clipOf[i] ?? -1;
      if (ci !== active) {
        active = ci;
        if (ci < 0) gl.disable(gl.STENCIL_TEST);
        else {
          const q = p.clips[ci]; gl.enable(gl.STENCIL_TEST); gl.clearStencil(0); gl.clear(gl.STENCIL_BUFFER_BIT); gl.colorMask(false, false, false, false);
          gl.stencilFunc(gl.ALWAYS, 0, 1); gl.stencilOp(gl.INVERT, gl.INVERT, gl.INVERT);
          gl.bindBuffer(gl.ARRAY_BUFFER, q.buf); gl.enableVertexAttribArray(0); gl.enableVertexAttribArray(1); gl.disableVertexAttribArray(2);
          gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, f * q.n * 8); gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 0, g * q.n * 8);
          gl.uniform2f(u.s, sx, sy); gl.uniform2f(u.o, ox, oy); gl.uniform1f(u.k, k); gl.drawArrays(gl.TRIANGLE_FAN, 0, q.n);
          gl.colorMask(true, true, true, true); gl.stencilFunc(gl.EQUAL, q.inv ? 0 : 1, 1); gl.stencilOp(gl.KEEP, gl.KEEP, gl.KEEP);
        }
      }
      const step = m.count * 4, base = set.off * 2;
      gl.bindBuffer(gl.ARRAY_BUFFER, p.pos); for (const n of [0, 1, 2]) gl.enableVertexAttribArray(n);
      gl.vertexAttribPointer(0, 2, gl.SHORT, false, 0, base + (set.still ? 0 : f * step)); gl.vertexAttribPointer(1, 2, gl.SHORT, false, 0, base + (set.still ? 0 : g * step));
      gl.bindBuffer(gl.ARRAY_BUFFER, m.uvb); gl.vertexAttribPointer(2, 2, gl.FLOAT, false, 0, 0); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, m.ib);
      gl.uniform2f(u.s, sx / p.scale, sy / p.scale); gl.uniform2f(u.o, ox, oy); gl.uniform1f(u.k, set.jump?.[f] ? 0 : k); gl.uniform1f(u.alpha, a / 255);
      gl.blendFunc(gl.ONE, m.screen ? gl.ONE_MINUS_SRC_COLOR : gl.ONE_MINUS_SRC_ALPHA);
      gl.bindTexture(gl.TEXTURE_2D, tex); gl.drawElements(gl.TRIANGLES, m.n, gl.UNSIGNED_SHORT, 0);
    }
    gl.disable(gl.STENCIL_TEST); gl.disable(gl.SCISSOR_TEST);
  }
  bone(p, at, i, count) { const [f, g, k] = RigView.span(p, at), a = (f * count + i) * 4, b = (g * count + i) * 4; return [0, 1, 2, 3].map(j => p.bones[a + j] + (p.bones[b + j] - p.bones[a + j]) * k); }
}
