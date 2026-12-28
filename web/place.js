// What the map knows about one spot: the visitor's own position, or a place they touch on the map.
// Everything is looked up in files the page has already loaded, inside the visitor's browser, so the
// position is never sent to FIMAN. tests/test_place_js.py checks the geometry.
(function (root) {
  "use strict";
  const M_PER_DEG = 111320;
  const NEAR_M = 100;    // look at least this far around the spot: the maps have cells of 30 to 100 m
  const VAGUE_M = 1000;  // a position less exact than this says nothing about one neighbourhood
  const reach = (accuracy) => Math.max(NEAR_M, Math.ceil((accuracy || 0) / 50) * 50);

  const polygons = (geom) => (geom.type === "Polygon" ? [geom.coordinates] : geom.coordinates);
  // Even-odd rule over all rings, so holes count as outside.
  function inPolygon(rings, lat, lon) {
    let hit = false;
    for (const r of rings) {
      for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
        const [xi, yi] = r[i], [xj, yj] = r[j];
        if (yi > lat !== yj > lat && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) hit = !hit;
      }
    }
    return hit;
  }
  const inside = (geom, lat, lon) => polygons(geom).some((p) => inPolygon(p, lat, lon));

  // Metres from a spot to the nearest point of an outline; 0 inside it.
  function metresTo(geom, lat, lon) {
    if (inside(geom, lat, lon)) return 0;
    const kx = M_PER_DEG * Math.cos((lat * Math.PI) / 180), ky = M_PER_DEG;
    let best = Infinity;
    for (const rings of polygons(geom)) {
      for (const r of rings) {
        for (let i = 1; i < r.length; i++) {
          const ax = (r[i - 1][0] - lon) * kx, ay = (r[i - 1][1] - lat) * ky;
          const dx = (r[i][0] - lon) * kx - ax, dy = (r[i][1] - lat) * ky - ay, len = dx * dx + dy * dy;
          const f = len ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / len)) : 0;
          best = Math.min(best, Math.hypot(ax + f * dx, ay + f * dy));
        }
      }
    }
    return best;
  }

  // Deepest water of the model run within `metres`: the properties of its depth class, or null.
  function deepest(geo, lat, lon, metres) {
    let best = null;
    for (const f of geo.features) {
      if ((!best || f.properties.class > best.class) && metresTo(f.geometry, lat, lon) <= metres) best = f.properties;
    }
    return best;
  }

  // The catchment around a spot; of nested ones the inner one.
  function catchmentAt(geo, lat, lon) {
    const all = geo.features.map((f) => ({ p: f.properties, g: f.geometry })).filter((f) => inside(f.g, lat, lon));
    const hit = all.find((f) => f.p.part_of) || all[0];
    return hit ? hit.p : null;
  }

  // The flood-prone class within `metres` on one picture (web map projection): 3 high, 2 medium, 1 lower,
  // 4 water seen by satellite, 5 not checked, 0 no mark. The highest risk found counts.
  // px: RGBA bytes of a w * h picture; bounds: [[south, west], [north, east]]; colours: classes 1 to 5.
  const RANK = [3, 2, 4, 1, 5];
  function proneClass(px, w, h, bounds, colours, lat, lon, metres) {
    const up = (a) => Math.log(Math.tan(Math.PI / 4 + (a * Math.PI) / 360));
    const [[s, west], [n, east]] = bounds, cell = (((east - west) / w) * M_PER_DEG) * Math.cos((lat * Math.PI) / 180);
    const cx = ((lon - west) / (east - west)) * w, cy = ((up(n) - up(lat)) / (up(n) - up(s))) * h, r = metres / cell;
    const rgb = colours.map((c) => parseInt(c.slice(1), 16)), found = new Set();
    for (let y = Math.max(0, Math.floor(cy - r)); y <= Math.min(h - 1, Math.floor(cy + r)); y++) {
      for (let x = Math.max(0, Math.floor(cx - r)); x <= Math.min(w - 1, Math.floor(cx + r)); x++) {
        // the cell's nearest edge, so that a cell the circle only touches counts too
        const dx = Math.max(x - cx, cx - x - 1, 0), dy = Math.max(y - cy, cy - y - 1, 0), i = 4 * (y * w + x);
        if (dx * dx + dy * dy > r * r || !px[i + 3]) continue;
        found.add(rgb.indexOf((px[i] << 16) | (px[i + 1] << 8) | px[i + 2]) + 1);
      }
    }
    return RANK.find((k) => found.has(k)) || 0;
  }
  const worst = (classes) => RANK.find((k) => classes.includes(k)) || 0;

  // Which view of the map a spot belongs to. The islands come first: the mainland's box reaches over the sea.
  function areaAt(areas, lat, lon) {
    const hit = ([w, s, e, n]) => lon >= w && lon <= e && lat >= s && lat <= n;
    return Object.keys(areas).sort((a, b) => (a === "mainland") - (b === "mainland")).find((id) => hit(areas[id].box)) || null;
  }

  const api = { NEAR_M, VAGUE_M, reach, inside, metresTo, deepest, catchmentAt, proneClass, worst, areaAt };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.FimanPlace = api;
})(typeof window !== "undefined" ? window : globalThis);
