// Real-time catchment flow, worked out in the visitor's own browser.
//
// The page asks Open-Meteo for the rain itself and turns it into flow, so it stays current even
// when the scheduled GitHub jobs run late. Same equations as src/fiman/catchments/hydrology.py and
// forecast.py; tests/test_live.py checks that both give the same numbers.
(function (root, make) {
  if (typeof module === "object" && module.exports) module.exports = make();
  else root.FimanLive = make();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";
  const STEP_H = 0.25, BANDS = 3, STORAGE_RATIO = 0.3, SUB = 4;
  const WET_MM = [18, 44.5, 71]; // 5-day rain at dry, normal and wet ground
  const PAST_DAYS = 6, FORECAST_DAYS = 3, EVENT_PAST_H = 24, HOUR = 3600e3;
  const MODELS = ["ecmwf_ifs025", "gfs_seamless", "icon_seamless"];
  const LEVELS = ["watch", "warning", "evacuate"];
  const RAINING_MM_H = 0.5; // catchment-mean rain in the last hour that counts as "raining now"
  const sum = (a) => a.reduce((x, y) => x + y, 0);

  function wetness(mm) {
    if (mm <= WET_MM[0]) return -1;
    if (mm >= WET_MM[2]) return 1;
    return mm < WET_MM[1] ? (mm - WET_MM[1]) / (WET_MM[1] - WET_MM[0]) : (mm - WET_MM[1]) / (WET_MM[2] - WET_MM[1]);
  }
  function curveNumber(cn, wet) {
    if (cn >= 98) return cn; // roofs, paving and water: no soil to dry out
    const edge = wet < 0 ? (4.2 * cn) / (10 - 0.058 * cn) : (23 * cn) / (10 + 0.13 * cn);
    return cn + Math.abs(wet) * (edge - cn);
  }
  function runoff(p, cn) {
    const s = 25400 / cn - 254, over = Math.max(p - 0.2 * s, 0);
    return (over * over) / (over + s + 1e-9);
  }
  const bandOf = (i, n) => Math.floor((i * BANDS) / n);

  // Flow (m3/s) every STEP_H. rain: mm per step for the lower, middle and upper band.
  function hydrograph(c, rain, wet) {
    const nz = c.zones.length, ns = rain[0].length, tc = c.tc_h;
    const n = ns + Math.ceil((6 * tc) / STEP_H);
    const cn = c.cn_values.map((v) => curveNumber(v, wet));
    // cumulative runoff of each zone, at the end of each step
    const excess = [];
    for (let i = 0; i < nz; i++) {
      const row = new Float64Array(ns + 1), r = rain[bandOf(i, nz)];
      let p = 0;
      for (let k = 0; k < ns; k++) {
        p += r[k];
        let q = 0;
        for (let j = 0; j < cn.length; j++) if (c.zones[i][j]) q += c.zones[i][j] * runoff(p, cn[j]);
        row[k + 1] = q;
      }
      excess.push(row);
    }
    const arrive = new Float64Array(n + 1);
    for (let i = 0; i < nz; i++) for (let s = 0; s < SUB; s++) {
      const delay = ((i + (s + 0.5) / SUB) * tc) / nz / STEP_H;
      for (let k = 0; k <= n; k++) {
        const x = Math.min(Math.max(k - delay, 0), ns), a = Math.min(Math.floor(x), ns - 1);
        arrive[k] += (excess[i][a] + (x - a) * (excess[i][a + 1] - excess[i][a])) / SUB;
      }
    }
    const c1 = STEP_H / (STORAGE_RATIO * tc + 0.5 * STEP_H), out = new Array(n);
    let o = 0;
    for (let k = 0; k < n; k++) {
      const inflow = ((arrive[k + 1] - arrive[k]) * c.area_km2 * 1e3) / (STEP_H * 3600);
      const next = c1 * inflow + (1 - c1) * o;
      out[k] = 0.5 * (o + next);
      o = next;
    }
    return out;
  }

  function wettest(rain, hours) {
    let best = 0, run = 0;
    rain.forEach((v, i) => { run += v - (i >= hours ? rain[i - hours] : 0); best = Math.max(best, run); });
    return best;
  }
  function levelFor(limits, q) {
    let hit = null;
    for (const lv of LEVELS) if (lv in limits && q >= limits[lv]) hit = lv;
    return hit;
  }

  // times: ms, end of each hour; rain: per weather model, hourly mm for the three bands.
  function assess(c, times, rain, now) {
    let first = times.findIndex((t) => t > now - EVENT_PAST_H * HOUR);
    if (first < 0) first = 0;
    const share = [0, 0, 0], per = 1 / STEP_H, start = times[first] - HOUR;
    c.zones.forEach((r, i) => { share[bandOf(i, c.zones.length)] += sum(r); });
    const total = sum(share), models = {};
    let last = times.findIndex((t) => t > now) - 1;
    if (last < -1) last = times.length - 1;
    for (const [m, bands] of Object.entries(rain)) {
      const mean = times.map((_, k) => sum(bands.map((b, j) => b[k] * share[j])) / total);
      const before = sum(mean.slice(Math.max(0, first - 120), first)), wet = wetness(before);
      const flow = hydrograph(c, bands.map((b) => b.slice(first).flatMap((v) => Array(per).fill(v / per))), wet);
      let k = 0;
      flow.forEach((q, i) => { if (q > flow[k]) k = i; });
      const at = Math.min(Math.max(Math.round((now - start) / HOUR / STEP_H) - 1, 0), flow.length - 1);
      models[m] = {
        rain_5day_before_mm: before, wetness: wet, event_rain_mm: sum(mean.slice(first)),
        max_24h_mm: wettest(mean.slice(first), 24), last_hour_mm: last >= 0 ? mean[last] : 0,
        last_24h_mm: sum(mean.slice(Math.max(0, last - 23), last + 1)),
        now_m3s: flow[at], rising: at > 3 && flow[at] > flow[at - 4] + 0.05,
        peak_m3s: flow[k], peak_time_utc: new Date(start + (k + 1) * STEP_H * HOUR).toISOString().slice(0, 16),
        level: levelFor(c.level_flows_m3s, flow[k]), level_now: levelFor(c.level_flows_m3s, flow[at]), flow,
      };
    }
    const order = Object.keys(models).sort((a, b) => models[a].peak_m3s - models[b].peak_m3s);
    const pick = order[Math.floor(order.length / 2)], r = models[pick], w = r.wetness;
    const thresholds = {};
    for (const [lv, byH] of Object.entries(c.rain_thresholds_mm)) {
      thresholds[lv] = {};
      for (const [h, v] of Object.entries(byH)) {
        thresholds[lv][h] = Math.round(v.normal + Math.abs(w) * ((w > 0 ? v.wet : v.dry) - v.normal));
      }
    }
    return { id: c.id, name: c.name, model: pick, ...r, start, ground: w < -0.5 ? "dry" : w > 0.5 ? "wet" : "normal",
             thresholds_now_mm: thresholds, models };
  }

  // What is happening: a flood level reached now, one expected, rain now, or nothing.
  // seen: ids of catchments where the satellite picture shows rain.
  function event(list, seen = []) {
    const rank = (lv) => LEVELS.indexOf(lv) + 1;
    const worst = (key) => list.filter((r) => r[key]).sort((a, b) => rank(b[key]) - rank(a[key]) || b.peak_m3s - a.peak_m3s);
    const now = worst("level_now"), soon = worst("level");
    const wet = list.filter((r) => r.last_hour_mm >= RAINING_MM_H || seen.includes(r.id)).sort((a, b) => b.last_hour_mm - a.last_hour_mm);
    if (now.length) return { kind: "flood", level: now[0].level_now, places: now, raining: wet };
    if (soon.length) return { kind: "coming", level: soon[0].level, places: soon, raining: wet };
    if (wet.length) return { kind: "rain", level: null, places: wet, raining: wet };
    return { kind: "quiet", level: null, places: [], raining: [] };
  }

  // ---------- words shared by the map and the dashboard
  const SW_NAMES = { mapinga: "Mto Mapinga", msimbazi: "Msimbazi (bonde lote)", "msimbazi-upper": "Msimbazi ya juu (Kinyerezi)",
                     kigamboni: "Mto wa pwani, Kigamboni" };
  const nameOf = (c, lang) => (lang === "sw" && SW_NAMES[c.id]) || c.name;
  const placeName = (name, lang) => lang === "sw" ? name.replace(" at ", ", ").replace(" near ", ", karibu na ") : name;
  const TEXT = {
    sw: { levels: { watch: "Tahadhari", warning: "Onyo", evacuate: "Hama sasa" },
      quiet: "Hakuna tukio la mafuriko", quietMore: "Hakuna mto unaotarajiwa kufikia kiwango cha tahadhari ndani ya siku 3.",
      rain: "Mvua inanyesha", rainMore: (p) => `Kwenye: ${p}. Hakuna mto unaotarajiwa kufikia kiwango cha tahadhari ndani ya siku 3.`,
      coming: (l) => `Mafuriko yanatarajiwa: ${l}`, flood: (l) => `Mafuriko sasa: ${l}`, more: (n) => ` na mengine ${n}`,
      place: (n, q, w) => `${n}: kilele m³/s ${q}, ${w}` },
    en: { levels: { watch: "Watch", warning: "Warning", evacuate: "Evacuate" },
      quiet: "No flood event", quietMore: "No river is expected to reach Watch level within 3 days.",
      rain: "Rain is falling", rainMore: (p) => `Over: ${p}. No river is expected to reach Watch level within 3 days.`,
      coming: (l) => `Flooding expected: ${l}`, flood: (l) => `Flooding now: ${l}`, more: (n) => ` and ${n} more`,
      place: (n, q, w) => `${n}: peak ${q} m³/s, ${w}` },
  };
  const flowText = (q) => q >= 10 ? Math.round(q).toLocaleString() : q < 0.05 ? "0" : q.toFixed(1);
  const local = (ms, lang, opts) => new Date(ms).toLocaleString(lang === "sw" ? "sw-TZ" : "en-GB",
    { timeZone: "Africa/Dar_es_Salaam", ...opts });
  const peakWhen = (r, lang) => local(Date.parse(r.peak_time_utc + "Z"), lang, { weekday: "short", hour: "2-digit", minute: "2-digit" });
  // The one message at the top of each page: colour class, headline and detail lines (plain text).
  function banner(e, lang) {
    const t = TEXT[lang], many = e.places.length - 4, rest = many > 0 ? t.more(many) : "";
    const names = e.places.slice(0, 4).map((r) => nameOf(r, lang)).join(", ") + rest;
    if (e.kind === "quiet") return { tone: "none", head: t.quiet, lines: [t.quietMore] };
    if (e.kind === "rain") return { tone: "rain", head: t.rain, lines: [t.rainMore(names)] };
    return { tone: e.level, head: t[e.kind](t.levels[e.level]),
             lines: e.places.slice(0, 4).map((r) => t.place(nameOf(r, lang), flowText(r.peak_m3s), peakWhen(r, lang))) };
  }

  const day = (ms) => new Date(ms).toISOString().slice(0, 10);
  // Live rain, or, for a past moment, the ERA5 record of it.
  function rainUrl(catchments, past) {
    const pts = catchments.flatMap((c) => c.band_points), q = new URLSearchParams({
      latitude: pts.map((p) => p[0]).join(","), longitude: pts.map((p) => p[1]).join(","),
      hourly: "precipitation", timezone: "GMT", timeformat: "unixtime" });
    if (past) {
      q.set("start_date", day(past - PAST_DAYS * 24 * HOUR)); q.set("end_date", day(past + FORECAST_DAYS * 24 * HOUR));
      q.set("models", "era5_seamless");
      return "https://archive-api.open-meteo.com/v1/archive?" + q;
    }
    q.set("past_days", PAST_DAYS); q.set("forecast_days", FORECAST_DAYS); q.set("models", MODELS.join(","));
    return "https://api.open-meteo.com/v1/forecast?" + q;
  }
  function parse(catchments, data, now) {
    const places = Array.isArray(data) ? data : [data], times = places[0].hourly.time.map((t) => t * 1000);
    const need = catchments.length * BANDS;
    if (places.length !== need) throw new Error(`rain for ${places.length} of ${need} places`);
    const series = {};
    for (const m of [...MODELS, "era5"]) {
      const rows = places.map((p) => p.hourly[m === "era5" ? "precipitation" : `precipitation_${m}`]);
      if (rows.every((r) => r && r.some((v) => v != null))) series[m] = rows.map((r) => r.map((v) => Math.max(v || 0, 0)));
    }
    if (!Object.keys(series).length) throw new Error("no weather model returned rain");
    const list = catchments.map((c, i) => assess(c, times,
      Object.fromEntries(Object.entries(series).map(([m, r]) => [m, r.slice(i * BANDS, (i + 1) * BANDS)])), now));
    return { now, catchments: list, event: event(list) };
  }
  async function run(catchments, past) {
    const r = await fetch(rainUrl(catchments, past), { cache: "no-store" });
    if (!r.ok) throw new Error(`rain service: ${r.status}`);
    const res = parse(catchments, await r.json(), past || Date.now());
    return { ...res, past: !!past, fetched_at: Date.now() };
  }

  // Rain rate seen by the Meteosat weather satellite (EUMETSAT H SAF H63), a new picture every 15 minutes.
  const SAT = "https://view.eumetsat.int/geoserver/", SAT_LAYER = "msg_iodc:h63";
  const SAT_FIRST = Date.UTC(2022, 11, 9, 8);
  const SAT_BOX = { w: 38.4, s: -7.6, e: 39.9, n: -6.1, size: 150 };
  async function satelliteTime() {
    const r = await fetch(SAT + "msg_iodc/h63/ows?service=WMS&version=1.3.0&request=GetCapabilities", { cache: "no-store" });
    const m = r.ok && (await r.text()).match(/<Dimension[^>]*name="time"[^>]*default="([^"]+)"/);
    if (!m) throw new Error("no satellite picture time");
    return Date.parse(m[1]);
  }
  // Browser only: the picture with dry (black) cells made clear, and whether it shows rain at a point.
  async function satellite(past) {
    if (past && past < SAT_FIRST) throw new Error("no satellite picture that far back");
    const time = past ? Math.floor(past / 900e3) * 900e3 : await satelliteTime();
    const b = SAT_BOX, r = await fetch(`${SAT}wms?` + new URLSearchParams({ service: "WMS", version: "1.1.1",
      request: "GetMap", layers: SAT_LAYER, styles: "", srs: "EPSG:4326", bbox: [b.w, b.s, b.e, b.n].join(","),
      width: b.size, height: b.size, format: "image/png", transparent: "true", time: new Date(time).toISOString() }));
    if (!r.ok || !/^image\//.test(r.headers.get("content-type") || "")) throw new Error(`satellite service: ${r.status}`);
    const bitmap = await createImageBitmap(await r.blob()), canvas = document.createElement("canvas");
    canvas.width = canvas.height = b.size;
    const g = canvas.getContext("2d");
    g.drawImage(bitmap, 0, 0);
    const px = g.getImageData(0, 0, b.size, b.size);
    for (let i = 0; i < px.data.length; i += 4) {
      if (px.data[i] + px.data[i + 1] + px.data[i + 2] < 30) px.data[i + 3] = 0;
    }
    g.putImageData(px, 0, 0);
    const rainAt = (lat, lon) => {
      const x = Math.floor(((lon - b.w) / (b.e - b.w)) * b.size), y = Math.floor(((b.n - lat) / (b.n - b.s)) * b.size);
      return x >= 0 && y >= 0 && x < b.size && y < b.size && px.data[(y * b.size + x) * 4 + 3] > 0;
    };
    let any = false;
    for (let i = 3; i < px.data.length && !any; i += 4) any = px.data[i] > 0;
    return { time, any, url: canvas.toDataURL(), bounds: [[b.s, b.w], [b.n, b.e]], rainAt };
  }

  return { STEP_H, SAT_FIRST, satellite, LEVELS, wetness, hydrograph, assess, event, rainUrl, parse, run,
           nameOf, placeName, flowText, local, peakWhen, banner };
});
