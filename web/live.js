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
  const STEP_H = 0.25, STORAGE_RATIO = 0.3, MUSKINGUM_X = 0.25, SUB = 4;
  const WET_MM = [18, 44.5, 71]; // 5-day rain at dry, normal and wet ground
  const PAST_DAYS = 7, FORECAST_DAYS = 3, EVENT_PAST_H = 48, HOUR = 3600e3;
  const MODELS = ["ecmwf_ifs025", "gfs_seamless", "icon_seamless"];
  const LEVELS = ["watch", "warning", "evacuate"];
  const RAINING_MM_H = 0.5; // catchment-mean rain in the last hour that counts as "raining now"
  const sum = (a) => a.reduce((x, y) => x + y, 0);

  // The page shows one area at a time, chosen by ?area= in its address. `box` is what the satellite rain
  // picture covers, [west, south, east, north]; `dir` is the folder of the area's own files.
  const AREAS = {
    mainland: { name: "Dar es Salaam", dir: "", box: [37.2, -7.9, 39.6, -6.2] }, // all of prone/region.geojson
    unguja: { name: "Unguja", dir: "unguja/", box: [39.10, -6.52, 39.65, -5.68] },
    pemba: { name: "Pemba", dir: "pemba/", box: [39.52, -5.52, 39.92, -4.82] },
  };
  const asked = typeof location === "undefined" ? null : new URLSearchParams(location.search).get("area");
  const area = Object.hasOwn(AREAS, asked || "") ? asked : "mainland", AREA = { id: area, island: area !== "mainland", ...AREAS[area] };
  // Where the page finds a file of this area: kept files are in prone/ and rain/, the rest in data/.
  const file = (path) => path.replace(/^(prone|rain|data)\//, `$1/${AREA.dir}`);
  const areaLink = (page, id) => page + (id === "mainland" ? "" : `?area=${id}`);
  // The switch between the areas, for the top of each page.
  const areaSwitch = (page, lang) => Object.keys(AREAS).map((id) => `<a href="${areaLink(page, id)}"` +
    `${id === area ? ' class="on" aria-current="page"' : ""}>${id === "mainland" ? { sw: "Tanzania Bara", en: "Mainland" }[lang] : AREAS[id].name}</a>`).join("");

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
  // Muskingum routing down a river that takes `hours` to travel, in reaches of up to half an hour.
  function route(flow, hours) {
    if (hours < 0.17) return flow;
    const n = Math.ceil(hours / 0.5), k = hours / n, d = k * (1 - MUSKINGUM_X) + STEP_H / 2;
    const a = (STEP_H / 2 - k * MUSKINGUM_X) / d, b = (STEP_H / 2 + k * MUSKINGUM_X) / d, c = 1 - STEP_H / d;
    for (let r = 0; r < n; r++) {
      let before = 0, out = 0;
      for (let i = 0; i < flow.length; i++) {
        const q = flow[i];
        out = a * q + b * before + c * out;
        before = q; flow[i] = out;
      }
    }
    return flow;
  }

  // Flow (m3/s) from one sub-catchment at the catchment outlet. rain: mm per step.
  function unitFlow(u, rain, wet) {
    const nz = u.zones.length, ns = rain.length, tc = u.tc_h;
    const n = ns + Math.ceil((6 * tc + u.route_h + 3 * Math.sqrt(u.route_h)) / STEP_H);
    const cn = u.cn_values.map((v) => curveNumber(v, wet));
    // cumulative runoff of each zone, at the end of each step
    const excess = u.zones.map(() => new Float64Array(ns + 1));
    let p = 0;
    for (let k = 0; k < ns; k++) {
      p += rain[k];
      const q = cn.map((v) => runoff(p, v));
      excess.forEach((row, i) => { row[k + 1] = sum(q.map((v, j) => v * u.zones[i][j])); });
    }
    const arrive = new Float64Array(n + 1);
    for (let i = 0; i < nz; i++) for (let s = 0; s < SUB; s++) {
      const delay = ((i + (s + 0.5) / SUB) * tc) / nz / STEP_H;
      for (let k = 0; k <= n; k++) {
        const x = Math.min(Math.max(k - delay, 0), ns), a = Math.min(Math.floor(x), ns - 1);
        arrive[k] += (excess[i][a] + (x - a) * (excess[i][a + 1] - excess[i][a])) / SUB;
      }
    }
    const c1 = STEP_H / (STORAGE_RATIO * tc + 0.5 * STEP_H), out = new Float64Array(n);
    let o = 0;
    for (let k = 0; k < n; k++) {
      const inflow = ((arrive[k + 1] - arrive[k]) * u.area_km2 * 1e3) / (STEP_H * 3600);
      const next = c1 * inflow + (1 - c1) * o;
      out[k] = 0.5 * (o + next);
      o = next;
    }
    return route(out, u.route_h);
  }

  // Flow (m3/s) at the catchment outlet every STEP_H. rain and wet: one per sub-catchment.
  function hydrograph(c, rain, wet) {
    const parts = c.units.map((u, i) => unitFlow(u, rain[i], wet[i]));
    const out = Array(Math.max(...parts.map((q) => q.length))).fill(0);
    for (const q of parts) q.forEach((v, k) => { out[k] += v; });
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

  // times: ms, end of each hour; rain: per weather model, hourly mm for each sub-catchment.
  function assess(c, times, rain, now) {
    let first = times.findIndex((t) => t > now - EVENT_PAST_H * HOUR);
    if (first < 0) first = 0;
    const per = 1 / STEP_H, start = times[first] - HOUR, models = {};
    const total = sum(c.units.map((u) => u.area_km2));
    const areaMean = (values) => sum(values.map((v, i) => v * c.units[i].area_km2)) / total;
    let last = times.findIndex((t) => t > now) - 1;
    if (last < -1) last = times.length - 1;
    for (const [m, series] of Object.entries(rain)) {
      const mean = times.map((_, k) => areaMean(series.map((r) => r[k])));
      const before = series.map((r) => sum(r.slice(Math.max(0, first - 120), first))), wet = before.map(wetness);
      const flow = hydrograph(c, series.map((r) => r.slice(first).flatMap((v) => Array(per).fill(v / per))), wet)
        .map((q) => q + (c.baseflow_m3s || 0));
      let k = 0;
      flow.forEach((q, i) => { if (q > flow[k]) k = i; });
      const at = Math.min(Math.max(Math.round((now - start) / HOUR / STEP_H) - 1, 0), flow.length - 1);
      models[m] = {
        rain_5day_before_mm: areaMean(before), wetness: areaMean(wet), event_rain_mm: sum(mean.slice(first)),
        max_24h_mm: wettest(mean.slice(first), 24), last_hour_mm: last >= 0 ? mean[last] : 0,
        last_24h_mm: sum(mean.slice(Math.max(0, last - 23), last + 1)),
        unit_24h_mm: series.map((r) => sum(r.slice(Math.max(0, last - 23), last + 1))),
        unit_max_24h_mm: series.map((r) => wettest(r.slice(last + 1, last + 73), 24)), // of the next 3 days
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
    return { id: c.id, name: c.name, name_sw: c.name_sw, model: pick, ...r, start, ground: w < -0.5 ? "dry" : w > 0.5 ? "wet" : "normal",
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
  const nameOf = (c, lang) => (lang === "sw" && (c.name_sw || SW_NAMES[c.id])) || c.name;
  const placeName = (name, lang) => lang === "sw" ? name.replace(" at ", ", ").replace(" near ", ", karibu na ") : name;
  const TEXT = {
    sw: { levels: { watch: "Tahadhari", warning: "Onyo", evacuate: "Hama sasa" },
      quiet: "Hakuna mafuriko ya mito yanayotarajiwa", low: "Maji yanaweza kutuama maeneo ya chini",
      lowMore: (n) => `Modeli ya kina inaonyesha maji ya m 0.3 au zaidi kwenye majengo takriban ${n}.`, quietMore: "Hakuna mto unaotarajiwa kufikia kiwango cha tahadhari ndani ya siku 3.",
      rain: "Mvua inanyesha", rainMore: (p) => `Kwenye: ${p}. Hakuna mto unaotarajiwa kufikia kiwango cha tahadhari ndani ya siku 3.`,
      coming: (l) => `Mafuriko yanatarajiwa: ${l}`, flood: (l) => `Mafuriko sasa: ${l}`, more: (n) => ` na mengine ${n}`,
      place: (n, q, w) => `${n}: kilele m³/s ${q}, ${w}`,
      notice: ["Toleo la majaribio: usilitegemee kwa usalama wako.", "Inaweza kukosa mafuriko halisi: kwa mvua ya setilaiti ilikosa mafuriko ya Msimbazi ya tarehe 17 Desemba 2026. Fuata tahadhari za TMA."],
      noticeIsland: ["Toleo la majaribio: usilitegemee kwa usalama wako.", "Inaweza kukosa mafuriko halisi: kwa mvua ya setilaiti ilionyesha siku sahihi mafuriko 2 tu kati ya 6 yaliyoripotiwa Unguja (2005–2020). Mafuriko ya mifereji ya mjini hayaonyeshwi. Fuata tahadhari za TMA."] },
    en: { levels: { watch: "Watch", warning: "Warning", evacuate: "Evacuate" },
      quiet: "No river flood expected", low: "Water may collect in low places",
      lowMore: (n) => `The depth model shows 0.3 m of water or more at about ${n} buildings.`, quietMore: "No river is expected to reach Watch level within 3 days.",
      rain: "Rain is falling", rainMore: (p) => `Over: ${p}. No river is expected to reach Watch level within 3 days.`,
      coming: (l) => `Flooding expected: ${l}`, flood: (l) => `Flooding now: ${l}`, more: (n) => ` and ${n} more`,
      place: (n, q, w) => `${n}: peak ${q} m³/s, ${w}`,
      notice: ["Test version: do not rely on it for your safety.", "It can miss real floods: with satellite rain it missed the Msimbazi flood of 17 December 2026. Follow TMA warnings."],
      noticeIsland: ["Test version: do not rely on it for your safety.", "It can miss real floods: with satellite rain it showed only 2 of 6 floods reported on Unguja (2005–2020) on the right days. Floods from town drains are not shown. Follow TMA warnings."] },
  };
  const flowText = (q) => q >= 10 ? Math.round(q).toLocaleString() : q < 0.05 ? "0" : q.toFixed(1);
  const local = (ms, lang, opts) => new Date(ms).toLocaleString(lang === "sw" ? "sw-TZ" : "en-GB",
    { timeZone: "Africa/Dar_es_Salaam", ...opts });
  const peakWhen = (r, lang) => local(Date.parse(r.peak_time_utc + "Z"), lang, { weekday: "short", hour: "2-digit", minute: "2-digit" });
  // The one message at the top of each page: colour class, headline and detail lines (plain text).
  // `run` is the result of the depth model for the same days, if there is one: rivers can stay low while it
  // shows water in low places, and then the message must not say that all is well.
  const LOW_PLACES = 100; // buildings; a few are flooded in every run, from errors of the terrain
  function banner(e, lang, run) {
    const t = TEXT[lang], many = e.places.length - 4, rest = many > 0 ? t.more(many) : "";
    const names = e.places.slice(0, 4).map((r) => nameOf(r, lang)).join(", ") + rest;
    const wet = (run && run.buildings && run.buildings[">=0.3m"]) || 0;
    const about = wet >= LOW_PLACES ? [t.lowMore(Number(wet.toPrecision(2)).toLocaleString("en"))] : [];
    if (about.length && (e.kind === "quiet" || e.kind === "rain"))
      return { tone: "rain", head: t.low, lines: [...about, e.kind === "rain" ? t.rainMore(names) : t.quietMore] };
    if (e.kind === "quiet") return { tone: "none", head: t.quiet, lines: [t.quietMore] };
    if (e.kind === "rain") return { tone: "rain", head: t.rain, lines: [t.rainMore(names)] };
    return { tone: e.level, head: t[e.kind](t.levels[e.level]),
             lines: e.places.slice(0, 4).map((r) => t.place(nameOf(r, lang), flowText(r.peak_m3s), peakWhen(r, lang))) };
  }

  // What visitors must know before they use any number here; shown at the top of both pages.
  const notice = (lang) => AREA.island ? TEXT[lang].noticeIsland : TEXT[lang].notice;

  const day = (ms) => new Date(ms).toISOString().slice(0, 10);
  // Where to ask for a sub-catchment's rain: its centre on a 0.05 degree grid, finer than the weather
  // models', so neighbours in the same cell share one request.
  const rainPlace = (u) => u.point.map((x) => (Math.floor(x * 20 + 0.5) / 20).toFixed(2)).join(",");
  const rainPlaces = (catchments) => [...new Set(catchments.flatMap((c) => c.units.map(rainPlace)))];
  // Live rain, or, for a past moment later than the satellite record, ERA5.
  function rainUrl(catchments, past) {
    const pts = rainPlaces(catchments).map((p) => p.split(",")), q = new URLSearchParams({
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
    const asked = rainPlaces(catchments);
    if (places.length !== asked.length) throw new Error(`rain for ${places.length} of ${asked.length} places`);
    const series = {};
    for (const m of [...MODELS, "era5"]) {
      const rows = places.map((p) => p.hourly[m === "era5" ? "precipitation" : `precipitation_${m}`]);
      if (rows.every((r) => r && r.some((v) => v != null))) series[m] = rows.map((r) => r.map((v) => Math.max(v || 0, 0)));
    }
    if (!Object.keys(series).length) throw new Error("no weather model returned rain");
    return all(catchments, times, now, (u) => Object.entries(series).map(([m, r]) => [m, r[asked.indexOf(rainPlace(u))]]));
  }
  // rainOf(sub-catchment): [weather model, hourly mm] pairs.
  function all(catchments, times, now, rainOf) {
    const list = catchments.map((c) => {
      const rain = {};
      for (const u of c.units) for (const [m, r] of rainOf(u)) (rain[m] = rain[m] || []).push(r);
      return assess(c, times, rain, now);
    });
    return { now, catchments: list, event: event(list) };
  }

  // A past moment from satellite rain (NOAA CMORPH, src/fiman/satrain.py): month files in rain/.
  const monthOf = (ms) => new Date(ms).toISOString().slice(0, 7);
  function rainMonths(past) {
    return [...new Set([past - PAST_DAYS * 24 * HOUR, past, past + FORECAST_DAYS * 24 * HOUR].map(monthOf))];
  }
  function parseMonths(catchments, months, past) {
    const from = Date.parse(day(past - PAST_DAYS * 24 * HOUR)), to = Date.parse(day(past + FORECAST_DAYS * 24 * HOUR)) + 24 * HOUR;
    const times = [], near = (list, x) => list.reduce((b, v, i) => (Math.abs(v - x) < Math.abs(list[b] - x) ? i : b), 0);
    for (let t = from + HOUR; t <= to; t += HOUR) times.push(t);
    const seen = new Map();
    const rainOf = (u) => {
      const key = u.point.join();
      if (!seen.has(key)) {
        const mm = new Array(times.length).fill(0);
        for (const m of months) {
          const cell = m.rain[near(m.lat, u.point[0]) * m.lon.length + near(m.lon, u.point[1])];
          const shift = (Date.parse(m.month + "-01") - from) / HOUR;
          for (let i = 0; i < cell.length; i += 2) if (cell[i] + shift >= 0 && cell[i] + shift < mm.length) mm[cell[i] + shift] = cell[i + 1];
        }
        seen.set(key, mm);
      }
      return [["cmorph", seen.get(key)]];
    };
    return all(catchments, times, past, rainOf);
  }
  async function run(catchments, past) {
    if (past) {
      const got = await Promise.all(rainMonths(past).map((m) => fetch(file(`rain/${m}.json`)).then((r) => (r.ok ? r.json() : null)).catch(() => null)));
      if (got.every(Boolean)) return { ...parseMonths(catchments, got, past), rain: "satellite", past: true, fetched_at: Date.now() };
    }
    const r = await fetch(rainUrl(catchments, past), { cache: "no-store" });
    if (!r.ok) throw new Error(`rain service: ${r.status}`);
    const res = parse(catchments, await r.json(), past || Date.now());
    return { ...res, rain: past ? "era5" : "live", past: !!past, fetched_at: Date.now() };
  }

  // Rain rate seen by the Meteosat weather satellite (EUMETSAT H SAF H63), a new picture every 15 minutes.
  const SAT = "https://view.eumetsat.int/geoserver/", SAT_LAYER = "msg_iodc:h63";
  const SAT_FIRST = Date.UTC(2022, 11, 9, 8);
  // The area's box in cells of 0.01 degrees.
  const satBox = ([w, s, e, n]) => ({ w, s, e, n, width: Math.round((e - w) * 100), height: Math.round((n - s) * 100) });
  async function satelliteTime() {
    const r = await fetch(SAT + "msg_iodc/h63/ows?service=WMS&version=1.3.0&request=GetCapabilities", { cache: "no-store" });
    const m = r.ok && (await r.text()).match(/<Dimension[^>]*name="time"[^>]*default="([^"]+)"/);
    if (!m) throw new Error("no satellite picture time");
    return Date.parse(m[1]);
  }
  // Browser only: the picture on the web map's projection, with dry (black) cells made clear, and whether
  // it shows rain at a point. The page cuts it to the river basins.
  async function satellite(past) {
    if (past && past < SAT_FIRST) throw new Error("no satellite picture that far back");
    const time = past ? Math.floor(past / 900e3) * 900e3 : await satelliteTime();
    const b = satBox(AREA.box), r = await fetch(`${SAT}wms?` + new URLSearchParams({ service: "WMS", version: "1.1.1",
      request: "GetMap", layers: SAT_LAYER, styles: "", srs: "EPSG:4326", bbox: [b.w, b.s, b.e, b.n].join(","),
      width: b.width, height: b.height, format: "image/png", transparent: "true", time: new Date(time).toISOString() }));
    if (!r.ok || !/^image\//.test(r.headers.get("content-type") || "")) throw new Error(`satellite service: ${r.status}`);
    const bitmap = await createImageBitmap(await r.blob()), canvas = document.createElement("canvas");
    canvas.width = b.width;
    canvas.height = b.height;
    const g = canvas.getContext("2d");
    g.drawImage(bitmap, 0, 0);
    const px = g.getImageData(0, 0, b.width, b.height);
    for (let i = 0; i < px.data.length; i += 4) {
      if (px.data[i] + px.data[i + 1] + px.data[i + 2] < 30) px.data[i + 3] = 0;
    }
    g.putImageData(px, 0, 0);
    const rainAt = (lat, lon) => {
      const x = Math.floor(((lon - b.w) / (b.e - b.w)) * b.width), y = Math.floor(((b.n - lat) / (b.n - b.s)) * b.height);
      return x >= 0 && y >= 0 && x < b.width && y < b.height && px.data[(y * b.width + x) * 4 + 3] > 0;
    };
    let any = false;
    for (let i = 3; i < px.data.length && !any; i += 4) any = px.data[i] > 0;
    // The rows are even steps of latitude; on the web map they are not.
    const flat = document.createElement("canvas"), out = flat.getContext("2d");
    flat.width = b.width;
    flat.height = b.height * 8;
    out.imageSmoothingEnabled = false;
    const up = (lat) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));
    const at = (i) => Math.round(((up(b.n) - up(b.n - (i * (b.n - b.s)) / b.height)) / (up(b.n) - up(b.s))) * flat.height);
    for (let i = 0; i < b.height; i++) out.drawImage(canvas, 0, i, b.width, 1, 0, at(i), b.width, at(i + 1) - at(i));
    return { time, any, url: flat.toDataURL(), bounds: [[b.s, b.w], [b.n, b.e]], rainAt };
  }

  return { STEP_H, SAT_FIRST, AREAS, AREA, file, areaLink, areaSwitch, satBox, satellite, LEVELS, wetness, hydrograph, assess, event, notice, rainUrl, parse, rainMonths, parseMonths, run,
           nameOf, placeName, flowText, local, peakWhen, banner };
});
