"""Rain-driven flood forecast around Dar es Salaam and on Unguja and Pemba (LISFLOOD-FP, rain on grid).

Every few hours the hourly rainfall that has fallen over the last two days and the forecast
for the next three days (Open-Meteo: GFS, ECMWF IFS and DWD ICON) are rained onto the terrain.
The terrain is cut along ridges, never across a river: each domain (config/flood_domains.geojson,
from fiman.library.basins) is one or more whole river basins; Pemba is one domain and Unguja two.
All domains run side by side on GitHub Actions. Each gets the rain of the weather-model run whose
total over it is the middle of the three, so one outlier model does not drive the map. What soaks
into the ground is taken off first, by land cover, soil and the rain of the five days before (SCS
curve number, the same as fiman.catchments), so the model gets only the water that runs off. The
model only runs when rain that could cause flooding has fallen or is forecast, for the mainland and
for each island apart.

    python -m fiman.models.forecast_flood rain --out rain.json          # fetch + decide
    python -m fiman.models.forecast_flood tile --rain rain.json --tile city --bin lisflood --out out
    python -m fiman.models.forecast_flood merge --rain rain.json --dir out --out web/data/flood_forecast

`rain --event apr` (or a date) replays a past flood: the same five days, with satellite rain (or ERA5).
`rain --storm 80` rains 80 mm in 24 hours on every basin instead ("What if heavy rain falls?").
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

from fiman import config, satrain
from fiman.catchments import hydrology as hy
from fiman.models import frames
from fiman.models import lisflood as lf

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
API_URL = "https://api.open-meteo.com/v1/forecast"
SEA_DEG = 0.05   # sea kept around a domain, so that its rivers can run out
WALL_M = 9000.0
WET_DAYS = 5     # rain this long before the run sets how wet the ground is
MODELS = ("ecmwf_ifs025", "gfs_seamless", "icon_seamless")


def settings() -> dict:
    return config.load_yaml(config.CONFIG_DIR / "models.yaml")


# ---------------------------------------------------------------- pure helpers (tested)
def domains() -> list[dict]:
    """Whole river basins that run together: id, region, resolution, shape, and the box around it with sea.

    An island is one domain, from sea to sea. Ground so porous that it has no streams (`no_streams`) is a
    domain of its own: there far more of the rain soaks in. What crosses the line between the two is
    lost to both (`beyond`: the other domain)."""
    from shapely import union_all
    from shapely.geometry import Polygon, shape

    geo = json.loads((config.CONFIG_DIR / "flood_domains.geojson").read_text(encoding="utf-8"))
    parts = [(config.MAINLAND, p["id"], p["resolution_m"], shape(f["geometry"]), None, False)
             for f in geo["features"] for p in [f["properties"]]]
    for island in config.ISLANDS:
        land = json.loads((config.web_folder("prone", island) / "region.geojson").read_text(encoding="utf-8"))
        porous = config.region_settings("basins", island).get("no_streams", [])
        land = shape(land["features"][0]["geometry"])
        rock = land.intersection(union_all([Polygon(ring) for ring in porous]))
        rest, res = land.difference(rock), config.load_aoi(island)["flood_resolution_m"]
        parts.append((island, island, res, rest, rock, False))
        if not rock.is_empty:
            parts.append((island, f"{island}-coral", res, rock, rest, True))
    out = []
    for region, name, res, g, beyond, porous in parts:
        w, s, e, n = g.bounds
        out.append({"id": name, "region": region, "resolution_m": float(res), "shape": g, "beyond": beyond,
                    "porous": porous, "box": [w - SEA_DEG, s - SEA_DEG, e + SEA_DEG, n + SEA_DEG]})
    return out


def of_region(rain: dict, region: str) -> dict:
    """The rain at the points of one region only."""
    at = [k for k, p in enumerate(rain["points"]) if p.get("region", region) == region]
    return {**rain, "points": [rain["points"][k] for k in at],
            **{what: {m: [v[k] for k in at] for m, v in rain[what].items()}
               for what in ("hourly", "before_mm") if what in rain}}


def region_box(doms: list[dict]) -> list[float]:
    """The box around all domains, [w, s, e, n]."""
    b = np.array([d["shape"].bounds for d in doms])
    return [float(v) for v in (*b[:, :2].min(axis=0), *b[:, 2:].max(axis=0))]


def grid_points(bbox: list[float], step: float, exclude: list[list[float]]) -> list[dict]:
    w, s, e, n = bbox
    pts = []
    for lat in np.arange(s + step / 2, n, step):
        for lon in np.arange(w + step / 2, e, step):
            if any(b[0] <= lon <= b[2] and b[1] <= lat <= b[3] for b in exclude):
                continue
            pts.append({"lat": round(float(lat), 4), "lon": round(float(lon), 4)})
    return pts


def rolling_max(values: np.ndarray, window: int = 24) -> float:
    """Largest total over `window` consecutive hours (values: hours along the last axis)."""
    v = np.nan_to_num(np.maximum(values, 0.0))
    if v.shape[-1] == 0:
        return 0.0
    c = np.cumsum(np.concatenate([np.zeros(v.shape[:-1] + (1,)), v], axis=-1), axis=-1)
    w = min(window, v.shape[-1])
    return float((c[..., w:] - c[..., :-w]).max())


def domain_rain(rain: dict, area) -> tuple[str, list[float], float]:
    """Weather model, hourly rain (mm/h) and rain of the days before (mm): means over the points in `area`."""
    from shapely.geometry import Point

    pts = [Point(p["lon"], p["lat"]) for p in rain["points"]]
    idx = [k for k, p in enumerate(pts) if area.contains(p)]
    if not idx:  # smaller than the point spacing: nearest point
        idx = [int(np.argmin([area.distance(p) for p in pts]))]
    series, before = {}, {}
    for m, vals in rain["hourly"].items():
        arr = np.array([[np.nan if v is None else v for v in vals[k]] for k in idx], dtype=float)
        if np.isfinite(arr).any():
            series[m] = np.nan_to_num(np.nanmean(np.maximum(arr, 0.0), axis=0))
            before[m] = float(np.mean([rain["before_mm"][m][k] for k in idx]))
    if not series:
        return "none", [0.0] * len(rain["times"]), 0.0
    order = sorted(series, key=lambda m: series[m].sum())
    pick = order[len(order) // 2]
    return pick, [round(float(v), 3) for v in series[pick]], round(before[pick], 1)


def split_before(rain: dict, hours: int) -> dict:
    """Take the first `hours` off the series and keep only their total at every point (`before_mm`)."""
    def total(v):
        return round(float(np.nansum([np.nan if x is None else max(x, 0) for x in v[:hours]])), 1)

    return {**rain, "times": rain["times"][hours:],
            "before_mm": {m: [total(v) for v in vals] for m, vals in rain["hourly"].items()},
            "hourly": {m: [v[hours:] for v in vals] for m, vals in rain["hourly"].items()}}


def storm_rain(total_mm: float, lc: dict) -> dict:
    """The same bell-shaped 24-hour storm everywhere, on normally wet ground, then hours to drain."""
    rates = lf.hyetograph(total_mm, lc["storm_hours"], lc["peak_hour"], lc["peak_width_h"])
    rates += [0.0] * (lc["run_hours"] - len(rates))
    start = dt.datetime(2000, 1, 1)
    return {"times": [(start + dt.timedelta(hours=h + 1)).isoformat() for h in range(len(rates))],
            "points": [{"lat": 0.0, "lon": 0.0}], "hourly": {"storm": [rates]},
            "before_mm": {"storm": [hy.NORMAL_MM]}, "storm_mm": total_mm}


def runoff(rates: list[float], cn: dict[float, float], wet: float) -> list[float]:
    """Hourly runoff (mm/h) of a domain. cn: share of the ground by curve number (condition II)."""
    total = np.cumsum(rates)
    out = sum(share * hy.runoff_mm(total, hy.cn_for(c, wet)) for c, share in cn.items())
    return [round(float(v), 3) for v in np.diff(out, prepend=0.0)]


def rain_series_file(rates_mm_h: list[float]) -> str:
    """LISFLOOD-FP time series: rate (mm/h) starting at each hour of the run."""
    rows = [(r, h) for h, r in enumerate(rates_mm_h)] + [(0.0, len(rates_mm_h))]
    return "# FIMAN rain forecast\n" + f"{len(rows)} hours\n" + "".join(f"{r:.4f} {h}\n" for r, h in rows)


def snapshot_times(n_files: int, run_s: int, saveint_s: int) -> list[int]:
    """Seconds after the start for each saved depth file (LISFLOOD-FP may or may not write t=0)."""
    expected = run_s // saveint_s
    start = 0 if n_files > expected else saveint_s
    return [start + k * saveint_s for k in range(n_files)]


# ---------------------------------------------------------------- rain + decision
def fetch_rain(points: list[dict], past_days: int, forecast_days: int, chunk: int = 60,
               tries: int = 5, event: str | None = None) -> dict:
    """Hourly rain at the points: around today, or around a past day (`event`)."""
    import requests

    if event:  # satellite rain where it is published, otherwise ERA5
        day = dt.date.fromisoformat(event)
        sat = [satrain.read([(p["lat"], p["lon"]) for p in points if p["region"] == region],
                            day - dt.timedelta(days=past_days), day + dt.timedelta(days=forecast_days - 1),
                            config.web_folder("rain", region))
               for region in dict.fromkeys(p["region"] for p in points)]  # points are in the order of regions
        if all(sat):
            return {"times": [t.isoformat(timespec="minutes") for t in sat[0][0]], "points": points,
                    "hourly": {"cmorph": np.round(np.concatenate([s[1] for s in sat]), 3).tolist()}}

    models = ("era5",) if event else MODELS
    if event:
        period = {"start_date": (day - dt.timedelta(days=past_days)).isoformat(),
                  "end_date": (day + dt.timedelta(days=forecast_days - 1)).isoformat()}
    else:
        period = {"past_days": past_days, "forecast_days": forecast_days}
    times, hourly = None, {m: [None] * len(points) for m in models}
    for a in range(0, len(points), chunk):
        part = points[a: a + chunk]
        params = {"latitude": ",".join(str(p["lat"]) for p in part),
                  "longitude": ",".join(str(p["lon"]) for p in part),
                  "hourly": "precipitation", "models": ",".join(models), "timezone": "GMT", **period}
        for attempt in range(tries):
            try:
                r = requests.get(ARCHIVE_URL if event else API_URL, params=params, timeout=120)
                r.raise_for_status()
                data = r.json()
                break
            except requests.RequestException as exc:  # 429 when the shared free quota is busy
                if attempt == tries - 1:
                    raise
                print(f"rain retry {attempt + 1}: {exc}", file=sys.stderr)
                time.sleep(30 * (attempt + 1))
        data = data if isinstance(data, list) else [data]
        for k, res in enumerate(data):
            h = res["hourly"]
            times = times or h["time"]
            for m in models:
                hourly[m][a + k] = h.get(f"precipitation_{m}") or h.get("precipitation")
        time.sleep(3)
    hourly = {m: v for m, v in hourly.items() if all(x is not None for x in v)}
    return {"times": times, "points": points, "hourly": hourly}


def decide(rain: dict, trigger_mm: float) -> dict:
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    t = [dt.datetime.fromisoformat(x) for x in rain["times"]]
    past = np.array([x <= now for x in t])
    worst, worst_past, worst_future = 0.0, 0.0, 0.0
    for vals in rain["hourly"].values():
        arr = np.array([[np.nan if v is None else v for v in row] for row in vals], dtype=float)
        worst = max(worst, rolling_max(arr))
        worst_past = max(worst_past, rolling_max(arr[:, past]))
        worst_future = max(worst_future, rolling_max(arr[:, ~past]))
    return {"max_24h_mm": round(worst, 1), "max_24h_past_mm": round(worst_past, 1),
            "max_24h_forecast_mm": round(worst_future, 1), "trigger_mm": trigger_mm,
            "run_model": worst >= trigger_mm}


def area_rain(rain: dict) -> dict:
    """Region-wide hourly rain per model: mean and wettest point (for the dashboard)."""
    out = {}
    for m, vals in rain["hourly"].items():
        arr = np.array([[np.nan if v is None else v for v in row] for row in vals], dtype=float)
        arr = np.maximum(arr, 0)
        out[m] = {"mean": [round(float(v), 2) for v in np.nan_to_num(np.nanmean(arr, axis=0))],
                  "max": [round(float(v), 2) for v in np.nan_to_num(np.nanmax(arr, axis=0))]}
    return out


# ---------------------------------------------------------------- one tile
def load_terrain(domain: list[float], crs: str, res: float):
    import odc.stac

    from fiman.flood_mapping import pc
    from fiman.library.__main__ import load_dem

    dem, affine = load_dem({"dem_collection": "cop-dem-glo-30", "crs": crs, "resolution_m": res}, domain)
    window = config.DateWindow(dt.date(2020, 1, 1), dt.date(2022, 12, 31))
    items = pc.search(pc.catalog(), "esa-worldcover", domain, window)
    wc = None
    if items:
        ds = odc.stac.load(pc.latest_set(items), bands=["map"], crs=crs, resolution=res,
                           bbox=domain, resampling="mode")
        wc = ds["map"].max("time").values[: dem.shape[0], : dem.shape[1]]
    return dem, affine, wc


def ground_cn(area, box: list[float], region: str, porous: bool = False) -> dict[float, float]:
    """Share of a domain's ground by curve number, roofs and paving apart (as in fiman.catchments). `porous`
    ground takes in water as the most open soils do (group A), whatever the soil map says."""
    from rasterio.features import geometry_mask

    from fiman.catchments import build

    dem, tr, cover, soil = build.load(box)
    cfg = config.region_settings("catchments", region)
    if porous:
        cfg = {**cfg, "curve_numbers": {k: [row[0]] * 4 for k, row in cfg["curve_numbers"].items()}}
    cn, sealed, _ = build.curve_numbers(cover, soil, cfg)
    inside = geometry_mask([area], dem.shape, tr, invert=True) & (dem > -9000)
    values, at = np.unique(cn[inside], return_inverse=True)
    share = np.bincount(at, weights=1 - sealed[inside]) / inside.sum()
    out = {float(v): float(x) for v, x in zip(values, share, strict=True)}
    out[float(hy.SEALED_CN)] = out.get(float(hy.SEALED_CN), 0.0) + float(sealed[inside].mean())
    return out


def river_cells(shape: tuple[int, int], affine, crs: str) -> np.ndarray:
    """Cells that the rivers on the map cross: those with a flow estimate, and those of the other basins."""
    from pyproj import Transformer
    from rasterio.features import rasterize
    from shapely import geometry
    from shapely.ops import transform

    to_crs = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform
    files = (config.CONFIG_DIR / "flood_rivers.geojson",
             *(config.web_folder("prone", r) / "basin-rivers.geojson" for r in config.REGIONS))
    lines = [transform(to_crs, geometry.shape(f["geometry"])) for p in files
             for f in json.loads(p.read_text(encoding="utf-8"))["features"]]
    return rasterize(lines, out_shape=shape, transform=affine, all_touched=True, dtype="uint8").astype(bool)


def run_tile(rain: dict, tile_id: str, binary: Path, out: Path, work: Path, max_minutes: float) -> dict:
    from pyproj import Transformer
    from rasterio.features import geometry_mask
    from shapely.geometry import Point
    from shapely.ops import transform

    cfg = settings()
    lc, fc = cfg["lisflood"], cfg["flood_forecast"]
    doms = domains()
    dom = next(d for d in doms if d["id"] == tile_id)
    region = dom["region"]
    aoi = config.load_aoi(region)
    doms = [d for d in doms if d["region"] == region]
    crs, res = lc["crs"], dom["resolution_m"]
    t0 = time.time()
    dem, affine, wc = load_terrain(dom["box"], crs, res)
    rows, cols = dem.shape
    sea = ~np.isfinite(dem) | (dem <= lc["sea_level_m"])
    # Other basins become a wall: their water is theirs, and the ridges between are where it stops.
    to_crs = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform
    keep = ~sea & geometry_mask([transform(to_crs, dom["shape"])], dem.shape, affine, all_touched=True,
                                invert=True)
    dem = np.where(np.isfinite(dem), dem, 0.0).astype("float32")
    if dom["beyond"]:  # water that crosses into the island's other domain is gone, as in the sea
        gone = ~sea & geometry_mask([transform(to_crs, dom["beyond"])], dem.shape, affine, invert=True)
        sea, keep = sea | gone, keep & ~gone
        dem[gone] = 0.0
    dem = np.where(keep | sea, dem, WALL_M).astype("float32")
    dem = lf.open_rivers(dem, sea, river_cells(dem.shape, affine, crs) & keep)
    dem = lf.level_hollows(dem, sea, lc["small_hollow_km2"] * 1e6 / res**2)
    n = lf.manning_grid(wc, lc["manning"]) if wc is not None else np.full(dem.shape, lc["manning"]["default"])
    xll, yll = affine.c, affine.f - rows * res
    run_dir = work / f"tile{tile_id}"
    (run_dir / "out").mkdir(parents=True, exist_ok=True)
    lf.write_asc(run_dir / "dem.asc", dem, xll, yll, res)
    lf.write_asc(run_dir / "n.asc", n.astype("float32"), xll, yll, res)
    (run_dir / "domain.bci").write_text(lf.bci_file(xll, yll, xll + cols * res, yll + rows * res))
    model, rates, before = domain_rain(of_region(rain, region), dom["shape"])
    wet = hy.wetness(before)
    if dom["porous"]:  # its openings do not fill up in a wet week, as the pores of soil do
        wet = min(wet, 0.0)
    run = runoff(rates, ground_cn(dom["shape"], dom["box"], region, dom["porous"]), wet)
    (run_dir / "f.rain").write_text(rain_series_file(run))
    run_s, save_s = len(rates) * 3600, int(fc["save_hours"]) * 3600
    par = lf.par_file("f", run_s, 0.0)  # soaking in is already taken off
    par = par.replace(f"saveint {run_s}", f"saveint {save_s}").replace("depthoff\n", "voutput\n")
    (run_dir / "f.par").write_text(par)
    print(f"tile {tile_id}: {cols} x {rows} cells, {model} rain {sum(rates):.0f} mm over {len(rates)} h, "
          f"{before:.0f} mm before (wetness {wet:.2f}), runoff {sum(run):.0f} mm",
          file=sys.stderr, flush=True)

    status = "ok"
    try:
        proc = subprocess.run([str(binary.resolve()), "f.par"], cwd=run_dir, capture_output=True, text=True,
                              timeout=max_minutes * 60)
        if proc.returncode != 0:
            print(proc.stdout[-3000:], proc.stderr[-2000:], file=sys.stderr)
            status = "failed"
    except subprocess.TimeoutExpired:
        status = "timeout"
    took = round(time.time() - t0)

    to_wgs = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform
    cc, rr = np.meshgrid(np.arange(cols) + 0.5, np.arange(rows) + 0.5)
    lon, lat = to_wgs(*(affine * (cc.ravel(), rr.ravel())))
    lon, lat = np.asarray(lon).reshape(rows, cols), np.asarray(lat).reshape(rows, cols)
    for b in aoi.get("exclude_boxes", []):
        keep &= ~((lon >= b[0]) & (lon <= b[2]) & (lat >= b[1]) & (lat <= b[3]))

    classes = [float(c) for c in lc["depth_classes_m"]]
    mx_path = run_dir / "out" / "f.max"
    depth = lf.read_asc(mx_path) if mx_path.exists() else np.zeros(dem.shape, dtype="float32")
    depth[~keep] = np.nan
    maxtm_path = run_dir / "out" / "f.maxtm"
    maxtm = lf.read_asc(maxtm_path) if maxtm_path.exists() else None
    cls = lf.classify(depth, classes)
    first = classes.index(float(lc.get("map_min_depth_m", classes[0]))) + 1
    geo = lf.depth_polygons(np.where(cls >= first, cls, 0).astype("uint8"), affine, crs, classes, res)

    # buildings (Overture) inside the basins
    b_rc = None
    try:
        from fiman.library import overture

        b_lon, b_lat = overture.buildings(dom["box"], overture.latest_release())
        bc, br = ~affine * to_crs(np.asarray(b_lon), np.asarray(b_lat))
        r_i, c_i = np.floor(br).astype(int), np.floor(bc).astype(int)
        ok = (r_i >= 0) & (r_i < rows) & (c_i >= 0) & (c_i < cols)
        b_rc = (r_i[ok], c_i[ok])
    except Exception as exc:  # noqa: BLE001 - depths still publish without building counts
        print(f"buildings skipped: {exc}", file=sys.stderr)

    def counts(d: np.ndarray) -> dict:
        dd = np.nan_to_num(d, nan=0.0)
        area = {f">={c}m": round(float((dd >= c).sum()) * res * res / 1e6, 3) for c in classes}
        blds = None
        if b_rc is not None:
            bd = dd[b_rc]
            blds = {f">={c}m": int((bd >= c).sum()) for c in classes}
        return {"flooded_km2": area, "buildings": blds}

    # flooded buildings, for the per-district breakdown done when tiles are merged
    flooded_buildings = []
    if b_rc is not None:
        bd = np.nan_to_num(depth[b_rc], nan=0.0)
        sel = bd >= classes[1]
        flooded_buildings = [[round(float(x), 5), round(float(y), 5), round(float(z), 2)] for x, y, z in
                             zip(lon[b_rc][sel], lat[b_rc][sel], bd[sel], strict=True)]

    # depth over time (saved every few hours)
    snaps = sorted((run_dir / "out").glob("f-*.wd"))
    secs = snapshot_times(len(snaps), run_s, save_s)
    timeline, shots, downhill = [], {}, []
    reg = frames.region(region_box(doms), float(fc["resolution_m"]))
    row0, col0, px_lon, px_lat = frames.window(reg, dom["shape"].bounds)
    px_x, px_y = to_crs(*np.meshgrid(px_lon, px_lat))
    px_c, px_r = ~affine * (px_x, px_y)
    px_r = np.clip(np.floor(px_r).astype(int), 0, rows - 1)
    px_c = np.clip(np.floor(px_c).astype(int), 0, cols - 1)
    for sec, p in zip(secs, snaps, strict=True):
        d = lf.read_asc(p)
        d[~keep] = np.nan
        timeline.append({"hour": sec // 3600, **counts(d)})
        if sec // 3600 < fc["frames_from_hour"] or not p.with_suffix(".Vx").exists():
            continue
        east, north = frames.centre_speed(*(lf.read_asc(p.with_suffix(s)) for s in (".Vx", ".Vy")))
        under = np.nan_to_num(d) >= lc["min_depth_m"]
        downhill.append(frames.downhill_share(dem + np.nan_to_num(d), east, north, under))
        shots[f"h{sec // 3600}"] = frames.encode(d, east, north, lc["min_depth_m"])[:, px_r, px_c]
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / f"frames_{tile_id}.npz", row=row0, col=col0,
                        hours=np.array([int(k[1:]) for k in shots], dtype=int), **shots)
    print(f"tile {tile_id}: {len(shots)} frames, share flowing downhill {downhill[-6:]}", file=sys.stderr)

    start = dt.datetime.fromisoformat(rain["times"][0]) - dt.timedelta(hours=1)
    radius = max(1, int(round(250 / res)))
    spots = []
    for h in aoi.get("hotspots", []):
        if not dom["shape"].contains(Point(h["lon"], h["lat"])):
            continue
        hc, hr = ~affine * to_crs(h["lon"], h["lat"])
        r0, c0 = int(hr), int(hc)
        win = depth[max(0, r0 - radius): r0 + radius + 1, max(0, c0 - radius): c0 + radius + 1]
        if not np.isfinite(win).any():
            spots.append({"name": h["name"], "lon": h["lon"], "lat": h["lat"], "max_depth_m": None})
            continue
        k = np.unravel_index(int(np.nanargmax(win)), win.shape)
        peak = None
        if maxtm is not None:
            tm = maxtm[max(0, r0 - radius): r0 + radius + 1, max(0, c0 - radius): c0 + radius + 1][k]
            if np.isfinite(tm) and tm >= 0:
                peak = (start + dt.timedelta(hours=float(tm))).isoformat(timespec="minutes")
        spots.append({"name": h["name"], "lon": h["lon"], "lat": h["lat"],
                      "max_depth_m": round(float(np.nanmax(win)), 2), "peak_time_utc": peak})

    result = {"tile": tile_id, "resolution_m": res, "status": status, "runtime_s": took, "rain_model": model,
              "rain_total_mm": round(sum(rates), 1), "rain_mm_h": rates, "rain_before_mm": before,
              "wetness": round(wet, 2), "runoff_mm": round(sum(run), 1), "cells": int(rows * cols),
              **counts(depth), "timeline": timeline, "hotspots": spots,
              "flooded_buildings": flooded_buildings}
    (out / f"tile_{tile_id}.json").write_text(json.dumps(result), encoding="utf-8")
    (out / f"tile_{tile_id}.geojson").write_text(json.dumps(geo), encoding="utf-8")
    print(f"tile {tile_id}: {status} in {took}s; >=0.3 m {result['flooded_km2']['>=0.3m']} km2, "
          f"buildings {result['buildings']}", file=sys.stderr)
    return result


# ---------------------------------------------------------------- merge
def add_counts(a: dict | None, b: dict | None) -> dict | None:
    if a is None or b is None:
        return a or b
    return {k: round(a.get(k, 0) + b.get(k, 0), 3) for k in set(a) | set(b)}


def merge_tiles(results: list[dict]) -> dict:
    """Region totals from per-tile results (pure; tested)."""
    tot = {"flooded_km2": None, "buildings": None}
    timeline: dict[int, dict] = {}
    for r in results:
        tot["flooded_km2"] = add_counts(tot["flooded_km2"], r["flooded_km2"])
        tot["buildings"] = add_counts(tot["buildings"], r.get("buildings"))
        for t in r.get("timeline", []):
            cur = timeline.setdefault(t["hour"], {"hour": t["hour"], "flooded_km2": None, "buildings": None})
            cur["flooded_km2"] = add_counts(cur["flooded_km2"], t["flooded_km2"])
            cur["buildings"] = add_counts(cur["buildings"], t.get("buildings"))
    spots = sorted([h for r in results for h in r.get("hotspots", [])],
                   key=lambda h: -(h["max_depth_m"] or 0))
    return {**tot, "timeline": [timeline[k] for k in sorted(timeline)], "hotspots": spots}


def districts_table(buildings: list[list[float]], threshold_m: float, region: str) -> list[dict]:
    from shapely.geometry import Point
    from shapely.strtree import STRtree

    lib = config.load_yaml(config.CONFIG_DIR / "library.yaml")
    aoi = config.load_aoi(region)
    from fiman.library.__main__ import district_polygons

    w, s, e, n = aoi["bbox"]
    ds = [(nm, g) for nm, g in district_polygons(f"{s},{w},{n},{e}", lib.get("district_admin_levels", [5, 6]),
                                                  lib["overpass_urls"])
          if nm not in aoi.get("exclude_districts", [])]
    if not ds:
        return []
    tree = STRtree([g for _, g in ds])
    rows = {nm: {"name": nm, "buildings": 0, "buildings_1m": 0} for nm, _ in ds}
    for x, y, d in buildings:
        if d < threshold_m:
            continue
        for i in tree.query(Point(x, y), predicate="within"):
            rows[ds[int(i)][0]]["buildings"] += 1
            rows[ds[int(i)][0]]["buildings_1m"] += int(d >= 1.0)
            break
    return sorted([r for r in rows.values() if r["buildings"]], key=lambda r: -r["buildings"])


def region_out(out: Path, region: str) -> Path:
    """The mainland's results lie in `out` itself, an island's in a folder of its own inside."""
    return out if region == config.MAINLAND else out / region


def tile_files(tile_dir: Path | None, region: str, name: str) -> list[Path]:
    """The files `name` (with {} for the domain) of one region's domains, as far as they exist."""
    if not tile_dir:
        return []
    paths = [tile_dir / name.format(d["id"]) for d in domains() if d["region"] == region]
    return sorted(p for p in paths if p.exists())


def read_tiles(tile_dir: Path | None, region: str) -> tuple[list[dict], list[dict]]:
    """Results of one region's domains, and their depth polygons."""
    results, maps = ([json.loads(p.read_text(encoding="utf-8")) for p in tile_files(tile_dir, region, name)]
                     for name in ("tile_{}.json", "tile_{}.geojson"))
    return results, [f for m in maps for f in m["features"]]


def merge(rain: dict, tile_dir: Path | None, out: Path, region: str) -> dict:
    cfg = settings()
    rain, out = of_region(rain, region), region_out(out, region)
    lc, fc = cfg["lisflood"], cfg["flood_forecast"]
    out.mkdir(parents=True, exist_ok=True)
    results, feats = read_tiles(tile_dir, region)
    if results:
        (out / "max_depth.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}),
                                               encoding="utf-8")
    start = dt.datetime.fromisoformat(rain["times"][0]) - dt.timedelta(hours=1)
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    summary = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "model": "LISFLOOD-FP 8.2, runoff on grid, one domain per group of whole river basins",
        "rain_source": "Open-Meteo hourly precipitation (ECMWF IFS, GFS, DWD ICON); per domain the model "
                       "with the middle total is used",
        "window_start_utc": start.isoformat(timespec="minutes"),
        "window_end_utc": rain["times"][-1],
        "now_hour": max(0, int((now - start).total_seconds() // 3600)),
        "resolution_m": fc["resolution_m"], "depth_classes_m": lc["depth_classes_m"],
        "decision": rain["decision"]["regions"][region],
        "rain": {"times_utc": rain["times"], "region": area_rain(rain)},
        "ran": bool(results),
        "tiles": [{k: r[k] for k in ("tile", "resolution_m", "status", "runtime_s", "rain_model",
                                     "rain_total_mm", "rain_mm_h", "rain_before_mm", "wetness", "runoff_mm",
                                     "flooded_km2", "buildings")} for r in results],
        "caveat": "Terrain is a 30 m surface model at 60 or 90 m; "
                  + ("the Ruvu is not modelled; " if region == config.MAINLAND else "")
                  + "drains and culverts are missing and the weather models are about 10-25 km apart. "
                  "Treat depths as indicative.",
    }
    if rain.get("event"):
        summary.update(event=rain["event"], rain_source="NOAA CMORPH satellite rain"
                       if "cmorph" in rain["hourly"] else "ERA5 (Open-Meteo archive)")
    if results:
        box = region_box([d for d in domains() if d["region"] == region])
        reg = frames.region(box, float(fc["resolution_m"]))
        pictures = frames.merge(tile_files(tile_dir, region, "frames_{}.npz"), reg, out)
        summary["frames"] = {**reg, "hours": pictures}
        summary.update(merge_tiles(results))
        summary["file"] = "max_depth.geojson"
        try:
            summary["districts"] = districts_table([b for r in results for b in r["flooded_buildings"]],
                                                   float(lc["depth_classes_m"][1]), region)
        except Exception as exc:  # noqa: BLE001 - Overpass is often busy
            print(f"districts skipped: {exc}", file=sys.stderr)
            summary["districts"] = []
    (out / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def merge_storm(rain: dict, tile_dir: Path, out: Path, region: str) -> dict:
    """One storm over all domains of a region, as a scenario of `fiman.models.lisflood.merge`."""
    out = region_out(out, region)
    results, feats = read_tiles(tile_dir, region)
    missing = ({d["id"] for d in domains() if d["region"] == region}
               - {r["tile"] for r in results if r["status"] == "ok"})
    if missing:  # a map with a basin left dry would look like "no flood here"
        raise RuntimeError(f"storm of {rain['storm_mm']} mm: no result for {', '.join(sorted(missing))}")
    name = f"rain_{rain['storm_mm']:.0f}mm"
    total = merge_tiles(results)
    del total["timeline"]
    total["hotspots"] = [{"name": h["name"], "max_depth_m": h["max_depth_m"]} for h in total["hotspots"]]
    res = {"name": name, "rain_24h_mm": rain["storm_mm"], "file": f"{name}.geojson", **total,
           "runoff_mm": {r["tile"]: r["runoff_mm"] for r in results},
           "runtime_s": max(r["runtime_s"] for r in results)}
    out.mkdir(parents=True, exist_ok=True)
    (out / res["file"]).write_text(json.dumps({"type": "FeatureCollection", "features": feats}),
                                   encoding="utf-8")
    (out / f"{name}.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    return lf.merge(out)


# ---------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.models.forecast_flood", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="step", required=True)
    a = sub.add_parser("rain", help="fetch rainfall, decide whether to run the model")
    a.add_argument("--out", required=True)
    a.add_argument("--event",
                   help="replay a past flood: a key of flood_forecast.events, or YYYY-MM-DD")
    a.add_argument("--storm", type=float, help="instead: a storm of this many mm in 24 hours, everywhere")
    a.add_argument("--force", action="store_true", help="run the model even without heavy rain")
    b = sub.add_parser("tile", help="run one domain")
    b.add_argument("--rain", required=True)
    b.add_argument("--tile", required=True)
    b.add_argument("--bin", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--work", default="/tmp/fiman-forecast")
    b.add_argument("--max-minutes", type=float, default=150)
    c = sub.add_parser("merge", help="combine domains into the published summary")
    c.add_argument("--rain", required=True)
    c.add_argument("--dir")
    c.add_argument("--out", required=True)
    d = sub.add_parser("tiles", help="print domain ids as JSON")
    d.add_argument("--rain", help="only the domains of regions where this rain is enough to run the model")
    args = p.parse_args(argv)
    cfg = settings()
    fc = cfg["flood_forecast"]

    if args.step == "tiles":
        run = {r: {"run_model": True} for r in config.REGIONS}
        if args.rain:
            run = json.loads(Path(args.rain).read_text(encoding="utf-8"))["decision"]["regions"]
        print(json.dumps([d["id"] for d in domains() if run[d["region"]]["run_model"]]))
    elif args.step == "rain" and args.storm:
        rain = storm_rain(args.storm, cfg["lisflood"])
        Path(args.out).write_text(json.dumps(rain), encoding="utf-8")
    elif args.step == "rain":
        pts = [{**p, "region": r} for r in config.REGIONS for p in
               grid_points(region_box([d for d in domains() if d["region"] == r]), float(fc["rain_step_deg"]),
                           config.load_aoi(r).get("exclude_boxes", []))]
        event = str(fc["events"].get(args.event, args.event)) if args.event else None
        rain = fetch_rain(pts, int(fc["past_days"]) + WET_DAYS, int(fc["forecast_days"]), event=event)
        rain = split_before(rain, WET_DAYS * 24)
        rain["event"] = event
        regions = {r: decide(of_region(rain, r), float(fc["trigger_mm"])) for r in config.REGIONS}
        if args.force or args.event:
            for one in regions.values():
                one["run_model"], one["forced"] = True, True
        dec = {"run_model": any(one["run_model"] for one in regions.values()), "regions": regions}
        rain["decision"] = dec
        Path(args.out).write_text(json.dumps(rain), encoding="utf-8")
        print(json.dumps(dec))
    elif args.step == "tile":
        rain = json.loads(Path(args.rain).read_text(encoding="utf-8"))
        run_tile(rain, args.tile, Path(args.bin), Path(args.out), Path(args.work), args.max_minutes)
    else:
        rain = json.loads(Path(args.rain).read_text(encoding="utf-8"))
        failed = 0
        for region in config.REGIONS:
            print("==", region)
            if "storm_mm" in rain:
                try:
                    done = merge_storm(rain, Path(args.dir), Path(args.out), region)["scenarios"]
                except RuntimeError as exc:  # the other regions still publish
                    print(exc, file=sys.stderr)
                    failed = 1
                    continue
                for s in done:
                    print(s["name"], s["runtime_s"], "s", s["flooded_km2"], s["buildings"], s["runoff_mm"])
                continue
            s = merge(rain, Path(args.dir) if args.dir else None, Path(args.out), region)
            keys = ("decision", "ran", "flooded_km2", "buildings")
            print(json.dumps({k: s.get(k) for k in keys}, indent=1))
            for h in s.get("hotspots", [])[:8]:
                print(h["name"], h["max_depth_m"], h.get("peak_time_utc"))
        return failed
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
