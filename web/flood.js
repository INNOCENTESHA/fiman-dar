// Plays the flood model on the map: how far the water reaches, how deep it is, how fast it moves and
// where to. The frames are written by src/fiman/models/frames.py, one PNG for every saved step, whose
// red, green and blue are numbers (depth, speed to the east, speed to the north), not a picture.
(function (root) {
  "use strict";
  const MERC = 6378137, HOUR = 3600e3;
  const DEPTH = Float32Array.from({ length: 256 }, (_, c) => (c / 100) ** 2);
  const SPEED = Float32Array.from({ length: 256 }, (_, c) => (c ? Math.sign(c - 128) * ((c - 128) / 63) ** 2 : 0));
  const MODES = {
    depth: { min: [0.15, 0.3, 0.5, 1, 2], colours: ["#c6dbef", "#9ecae1", "#6baed6", "#3182bd", "#08519c"] },
    speed: { min: [0, 0.2, 0.5, 1, 2], colours: ["#e3d3ee", "#c49bd6", "#9b5fb8", "#74308f", "#430d5c"] },
    danger: { min: [1, 2, 3, 4, 5], colours: ["#fdeec0", "#fdc863", "#f28e2b", "#c8431b", "#7a1206"] },
  };
  const DRY = 0.15;

  // Hazard classes H1 to H5/H6 of the Australian guideline 7-3 (AIDR, 2017), as 1 to 5:
  // 1 low, 2 small cars, 3 all cars, children and the elderly, 4 everyone, 5 buildings too.
  function danger(d, v) {
    const dv = d * v;
    if (dv <= 0.3 && d <= 0.3 && v <= 2) return 1;
    if (dv <= 0.6 && d <= 0.5 && v <= 2) return 2;
    if (dv <= 0.6 && d <= 1.2 && v <= 2) return 3;
    if (dv <= 1 && d <= 2 && v <= 2) return 4;
    return 5;
  }
  const value = (mode, d, v) => (mode === "depth" ? d : mode === "speed" ? v : danger(d, v));
  function classOf(mode, x) {
    const m = MODES[mode].min;
    let k = m.length - 1;
    while (k > 0 && x < m[k]) k--;
    return k;
  }

  // Which two saved steps lie around an hour, and how far between them it is.
  function around(hours, h) {
    let i = 0;
    while (i < hours.length - 1 && hours[i + 1] <= h) i++;
    const j = Math.min(i + 1, hours.length - 1), span = hours[j] - hours[i];
    return { i, j, f: span ? Math.max(0, Math.min(1, (h - hours[i]) / span)) : 0 };
  }

  // One level of detail: planes of codes, w * h. Halving keeps the deepest of each four cells, so narrow
  // channels stay visible when the map is zoomed out.
  function halve(g) {
    const w = Math.ceil(g.w / 2), h = Math.ceil(g.h / 2), o = { w, h, d: new Uint8Array(w * h), e: new Uint8Array(w * h), n: new Uint8Array(w * h) };
    for (let y = 0; y < g.h; y++) {
      for (let x = 0, a = y * g.w; x < g.w; x++, a++) {
        const d = g.d[a];
        if (!d) continue;
        const b = (y >> 1) * w + (x >> 1);
        if (d > o.d[b]) { o.d[b] = d; o.e[b] = g.e[a]; o.n[b] = g.n[a]; }
      }
    }
    return o;
  }
  function fromRgba(px, w, h) {
    const g = { w, h, d: new Uint8Array(w * h), e: new Uint8Array(w * h), n: new Uint8Array(w * h) };
    for (let i = 0, p = 0; p < px.length; i++, p += 4) { g.d[i] = px[p]; g.e[i] = px[p + 1]; g.n[i] = px[p + 2]; }
    const levels = [g];
    while (levels.length < 4) levels.push(halve(levels[levels.length - 1]));
    return levels;
  }

  // Depth and speed at a column and row (fractions allowed), between two steps. Neighbouring cells are
  // blended, which rounds the water's edge; speed comes from the wet cells only.
  function sample(A, B, f, x, y, out) {
    const w = A.w, h = A.h, x0 = Math.floor(x), y0 = Math.floor(y), fx = x - x0, fy = y - y0;
    let d = 0, e = 0, n = 0, wet = 0;
    for (let q = 0; q < 4; q++) {
      const cx = x0 + (q & 1), cy = y0 + (q >> 1);
      if (cx < 0 || cy < 0 || cx >= w || cy >= h) continue;
      const k = cy * w + cx, s = (q & 1 ? fx : 1 - fx) * (q >> 1 ? fy : 1 - fy);
      const a = A.d[k], b = B.d[k];
      if (a) { const u = s * (1 - f); d += u * DEPTH[a]; e += u * SPEED[A.e[k]]; n += u * SPEED[A.n[k]]; wet += u; }
      if (b) { const u = s * f; d += u * DEPTH[b]; e += u * SPEED[B.e[k]]; n += u * SPEED[B.n[k]]; wet += u; }
    }
    out.d = d; out.e = wet ? e / wet : 0; out.n = wet ? n / wet : 0;
    return d;
  }

  // Square kilometres of water in every class at one step.
  function areas(g, mode, cellKm2) {
    const out = MODES[mode].min.map(() => 0);
    for (let i = 0; i < g.d.length; i++) {
      if (!g.d[i]) continue;
      const v = mode === "depth" ? 0 : Math.hypot(SPEED[g.e[i]], SPEED[g.n[i]]);
      out[classOf(mode, value(mode, DEPTH[g.d[i]], v))]++;
    }
    return out.map((n) => n * cellKm2);
  }

  const toMerc = (lat, lon) => [(lon * Math.PI / 180) * MERC, Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) * MERC];

  // ---------- in the browser
  class Player {
    // base: folder of the result; summary: its summary.json; onChange: called after every redraw
    constructor(map, base, summary, onChange) {
      Object.assign(this, { map, base, summary, onChange, mode: "depth", cache: new Map(), playing: false, follow: false, run: 0 });
      this.reg = summary.frames;
      this.files = summary.frames.hours;
      this.hours = this.files.map((x) => x.hour);
      this.start = Date.parse(summary.window_start_utc + "Z");
      const lat = 2 * Math.atan(Math.exp((this.reg.y0 - (this.reg.height * this.reg.pixel) / 2) / MERC)) - Math.PI / 2;
      this.cellKm2 = (this.reg.pixel * Math.cos(lat)) ** 2 / 1e6;
      this.hour = this.hours[0];
      this.still = root.matchMedia && root.matchMedia("(prefers-reduced-motion: reduce)").matches;
      const pane = map.getPane("water") || map.createPane("water");
      pane.style.zIndex = 390; // above the background map, below outlines and markers
      pane.style.pointerEvents = "none";
      [this.water, this.flow] = ["water", "flow"].map((name) => {
        const c = document.createElement("canvas");
        c.className = `flood-${name} leaflet-zoom-hide`;
        pane.appendChild(c);
        return c;
      });
      this.redraw = () => { this.place(); this.draw(); };
      map.on("moveend zoomend resize", this.redraw);
      this.particles = [];
      this.place();
      this.tick = this.tick.bind(this);
      this.raf = requestAnimationFrame(this.tick);
    }
    remove() {
      cancelAnimationFrame(this.raf);
      this.map.off("moveend zoomend resize", this.redraw);
      this.water.remove(); this.flow.remove(); this.gone = true;
    }
    setVisible(show) {
      this.water.style.display = this.flow.style.display = show ? "" : "none";
      this.hidden = !show;
      if (!show) this.play(false);
    }
    hourOf(ms) { return (ms - this.start) / HOUR; }
    timeOf(hour) { return this.start + hour * HOUR; }
    async frame(i) {
      if (!this.cache.has(i)) {
        const p = (async () => {
          const r = await fetch(`${this.base}/${this.files[i].file}?v=${encodeURIComponent(this.summary.generated_at)}`);
          if (!r.ok) throw new Error(`${this.files[i].file}: ${r.status}`);
          const img = await createImageBitmap(await r.blob(), { colorSpaceConversion: "none", premultiplyAlpha: "none" });
          const c = document.createElement("canvas");
          c.width = img.width; c.height = img.height;
          const g = c.getContext("2d", { willReadFrequently: true });
          g.drawImage(img, 0, 0);
          return fromRgba(g.getImageData(0, 0, c.width, c.height).data, c.width, c.height);
        })();
        p.catch(() => this.cache.delete(i));
        this.cache.set(i, p);
      } else { const p = this.cache.get(i); this.cache.delete(i); this.cache.set(i, p); }
      while (this.cache.size > 5) this.cache.delete(this.cache.keys().next().value);
      return this.cache.get(i);
    }
    async show(hour) {
      this.hour = Math.max(this.hours[0], Math.min(this.hours[this.hours.length - 1], hour));
      const run = ++this.run, k = around(this.hours, this.hour);
      const [A, B] = await Promise.all([this.frame(k.i), this.frame(k.j)]);
      if (run !== this.run || this.gone) return;
      this.now = { A, B, f: k.f, k };
      this.draw();
      if (this.playing && k.j + 1 < this.files.length) this.frame(k.j + 1).catch(() => {});
    }
    setMode(mode) { this.mode = mode; this.draw(); }
    place() {
      const s = this.map.getSize(), o = this.map.containerPointToLayerPoint([0, 0]);
      for (const c of [this.water, this.flow]) { c.width = s.x; c.height = s.y; L.DomUtil.setPosition(c, o); }
      const a = this.map.containerPointToLatLng([0, 0]), b = this.map.containerPointToLatLng([s.x, s.y]);
      const [ax, ay] = toMerc(a.lat, a.lng), [bx, by] = toMerc(b.lat, b.lng);
      // cells per screen pixel, and the cell at the screen's corner
      this.view = { u0: (ax - this.reg.x0) / this.reg.pixel, v0: (this.reg.y0 - ay) / this.reg.pixel,
        du: (bx - ax) / this.reg.pixel / s.x, dv: (ay - by) / this.reg.pixel / s.y };
      this.particles = [];
    }
    level() { return Math.max(0, Math.min(3, Math.round(Math.log2(this.view.du)))); }
    draw() {
      if (!this.now || this.gone) return;
      const { A, B, f } = this.now, l = this.level(), z = 2 ** l, a = A[l], b = B[l], { u0, v0, du, dv } = this.view;
      const W = this.water.width, H = this.water.height;
      if (!W || !H) return;
      const g = this.water.getContext("2d"), img = g.createImageData(W, H), px = new Uint32Array(img.data.buffer);
      const rgba = MODES[this.mode].colours.map((c) => {
        const n = parseInt(c.slice(1), 16);
        return ((215 << 24) | ((n & 255) << 16) | (n & 0xff00) | (n >> 16)) >>> 0;
      });
      const out = {}, spots = [], x0 = Math.max(0, Math.floor(-u0 / du)), x1 = Math.min(W, Math.ceil((this.reg.width - u0) / du));
      for (let y = Math.max(0, Math.floor(-v0 / dv)); y < H; y++) {
        const v = (v0 + (y + 0.5) * dv) / z - 0.5;
        if (v > a.h) break;
        for (let x = x0; x < x1; x++) {
          const d = sample(a, b, f, (u0 + (x + 0.5) * du) / z - 0.5, v, out);
          if (d < DRY) continue;
          const s = Math.hypot(out.e, out.n);
          px[y * W + x] = rgba[classOf(this.mode, value(this.mode, d, s))];
          if (s > 0.05 && (x * 7 + y * 13) % 11 === 0) spots.push(x, y);
        }
      }
      g.putImageData(img, 0, 0);
      this.spots = spots;
      if (this.onChange) this.onChange(this);
    }
    // Short lines that drift with the water: faster water, faster lines.
    drift(dt) {
      const g = this.flow.getContext("2d"), W = this.flow.width, H = this.flow.height;
      g.globalCompositeOperation = "destination-out";
      g.fillStyle = `rgba(0,0,0,${Math.min(1, dt * 2.6)})`;
      g.fillRect(0, 0, W, H);
      g.globalCompositeOperation = "source-over";
      if (!this.now || !this.spots || !this.spots.length) return;
      const want = Math.min(700, Math.ceil(this.spots.length / 6)), P = this.particles;
      while (P.length > want) P.pop();
      const born = () => { const k = 2 * Math.floor((Math.random() * this.spots.length) / 2); return { x: this.spots[k] + Math.random(), y: this.spots[k + 1] + Math.random(), age: Math.random() * 1.5 }; };
      while (P.length < want) P.push(born());
      const { A, B, f } = this.now, l = this.level(), z = 2 ** l, { u0, v0, du, dv } = this.view, out = {};
      g.strokeStyle = "rgba(255,255,255,.95)"; g.lineWidth = 1.4; g.beginPath();
      for (let i = 0; i < P.length; i++) {
        const p = P[i], d = sample(A[l], B[l], f, (u0 + p.x * du) / z - 0.5, (v0 + p.y * dv) / z - 0.5, out), s = Math.hypot(out.e, out.n);
        p.age += dt;
        if (d < DRY || s < 0.03 || p.age > 2.5) { P[i] = born(); continue; }
        const step = ((6 + 26 * Math.sqrt(s)) * dt) / s, x = p.x + out.e * step, y = p.y - out.n * step;
        g.moveTo(p.x, p.y); g.lineTo(x, y);
        p.x = x; p.y = y;
      }
      g.stroke();
    }
    tick(ms) {
      if (this.gone) return;
      this.raf = requestAnimationFrame(this.tick);
      const dt = Math.min(0.1, (ms - (this.last || ms)) / 1000);
      if (dt < 0.03) { this.last = this.last || ms; return; } // about 30 a second is enough
      this.last = ms;
      if (this.playing && !this.waiting) {
        const end = this.hours[this.hours.length - 1];
        if (this.hour >= end) { this.playing = false; if (this.onChange) this.onChange(this); } else {
          this.waiting = true;
          this.show(this.hour + dt * 3).catch((e) => { this.playing = false; console.error(e); }).finally(() => { this.waiting = false; });
        }
      }
      if (!this.still && !this.hidden) this.drift(dt);
    }
    play(on) {
      this.playing = on; this.follow = false;
      if (on && this.hour >= this.hours[this.hours.length - 1]) this.hour = this.hours[0];
    }
    at(latlng) {
      if (!this.now) return null;
      const [x, y] = toMerc(latlng.lat, latlng.lng), out = {};
      const d = sample(this.now.A[0], this.now.B[0], this.now.f, (x - this.reg.x0) / this.reg.pixel - 0.5, (this.reg.y0 - y) / this.reg.pixel - 0.5, out);
      return d >= DRY ? { depth: d, speed: Math.hypot(out.e, out.n), danger: danger(d, Math.hypot(out.e, out.n)) } : null;
    }
    areas() { // of the saved step nearest to the time shown
      const { A, B, f, k } = this.now, i = f < 0.5 ? k.i : k.j, key = `${this.mode}${i}`;
      if (this.areaKey !== key) { this.areaKey = key; this.area = areas((f < 0.5 ? A : B)[0], this.mode, this.cellKm2); }
      return this.area;
    }
  }

  const api = { DEPTH, SPEED, MODES, danger, classOf, around, fromRgba, halve, sample, areas, toMerc, Player };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.FimanFlood = api;
})(typeof window !== "undefined" ? window : globalThis);
