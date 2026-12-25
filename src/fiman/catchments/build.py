"""Outline each catchment from open data and work out its flood response.

    python -m fiman.catchments.build        # writes web/data/catchments/

Data (all open, read straight from public cloud buckets, no account): Copernicus GLO-30 terrain,
ESA WorldCover 2021 land cover, iSDAsoil 30 m soil texture, and OpenStreetMap rivers and streams
(through Overture Maps), which are burned into the terrain so that the catchments follow them.
Only needs re-running when config/catchments.yaml or the method changes.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

from fiman import config
from fiman.catchments import hydrology as hy
from fiman.library import overture, streams

DEM = "/vsicurl/https://copernicus-dem-30m.s3.amazonaws.com/{0}/{0}.tif"
WORLDCOVER = ("/vsicurl/https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
              "ESA_WorldCover_10m_2021_v200_{0}_Map.tif")
SOIL = "/vsicurl/https://isdasoil.s3.amazonaws.com/soil_data/texture_class/texture_class.tif"
ZONES = 15
OUT = config.CONFIG_DIR.parent / "web" / "data" / "catchments"


def _ns(lat: int) -> str:
    return f"S{-lat:02d}" if lat < 0 else f"N{lat:02d}"


def load(bbox):
    """Terrain grid (about 30 m), and land cover and soil texture on the same grid."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.merge import merge
    from rasterio.vrt import WarpedVRT

    w, s, e, n = bbox
    names = [f"Copernicus_DSM_COG_10_{_ns(la)}_00_E{lo:03d}_00_DEM"
             for la in range(math.floor(s), math.ceil(n)) for lo in range(math.floor(w), math.ceil(e))]
    dem, tr = merge([rasterio.open(DEM.format(x)) for x in names], bounds=bbox)
    dem = np.where(dem[0] <= 0, -9999, dem[0]).astype("float32")
    grid = {"crs": "EPSG:4326", "transform": tr, "height": dem.shape[0], "width": dem.shape[1]}
    cover = np.zeros(dem.shape, "uint8")
    for la in range(3 * math.floor(s / 3), math.ceil(n), 3):
        for lo in range(3 * math.floor(w / 3), math.ceil(e), 3):
            with rasterio.open(WORLDCOVER.format(f"{_ns(la)}E{lo:03d}")) as src, \
                    WarpedVRT(src, resampling=Resampling.mode, **grid) as vrt:
                a = vrt.read(1)
            cover = np.where(a > 0, a, cover)
    with rasterio.open(SOIL) as src, WarpedVRT(src, resampling=Resampling.nearest, **grid) as vrt:
        soil = vrt.read()
    return dem, tr, cover, soil


def curve_numbers(cover: np.ndarray, soil: np.ndarray,
                  cfg: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per cell: curve number of the unsealed ground (condition II), sealed share, and soil group.

    The group is 0-3 for A-D, the tighter of two soil layers.
    """
    group_of = np.full(256, 1)  # unmapped soil (under dense city or water): group B
    for k, g in cfg["soil_groups"].items():
        group_of[int(k)] = "ABCD".index(g)
    top, sub = soil
    group = np.maximum(group_of[top], np.where(sub == 255, 0, group_of[sub]))
    cn = np.full(cover.shape, 75.0)
    for cls, row in cfg["curve_numbers"].items():
        cn = np.where(cover == int(cls), np.array(row, float)[group], cn)
    sealed = np.zeros(cover.shape)
    for cls, share in cfg["sealed_share"].items():
        sealed[cover == int(cls)] = share
    return cn, sealed, group


def smooth_slope(dem: np.ndarray, tr) -> np.ndarray:
    """Land slope from terrain averaged over ~150 m, because GLO-30 includes roofs and trees."""
    from scipy.ndimage import uniform_filter

    land = dem > -9000
    z = uniform_filter(np.where(land, dem, 0.0), 5)
    z = np.where(land, z / np.maximum(uniform_filter(land.astype("float32"), 5), 0.04), np.nan)
    lat = tr.f + (np.arange(dem.shape[0]) + 0.5) * tr.e
    gy, gx = np.gradient(z)
    dx = tr.a * 111_320 * np.cos(np.radians(lat))[:, None]
    return np.nan_to_num(np.hypot(gx / dx, gy / (abs(tr.e) * 110_574)), nan=0.001)


def travel_hours(flw, dem, slope, cover, upa, dist, cfg) -> np.ndarray:
    """Hours for water to flow from each cell to the sea: overland, then along channels."""
    ch = cfg["channel"]
    z = flw.dem_adjust(dem).ravel()
    ds = flw.idxs_ds
    far = np.arange(ds.size)
    for _ in range(35):  # about 1 km downstream, to smooth the river slope
        far = np.where(ds[far] >= 0, ds[far], far)
    d = dist.ravel()
    run = np.maximum(d - d[far], 30.0)
    ch_slope = np.maximum((z - z[far]) / run, 3e-4).reshape(dem.shape)
    k = np.full(dem.shape, 2.1)
    for cls, v in cfg["overland_k"].items():
        k[cover == int(cls)] = v
    v = np.clip(k * np.sqrt(np.maximum(slope, 0.002)), 0.03, 2.0)
    depth = ch["depth_a"] * np.maximum(upa, 0.01) ** ch["depth_b"]
    vc = np.clip(depth ** (2 / 3) * np.sqrt(ch_slope) / ch["manning_n"], ch["v_min"], ch["v_max"])
    v = np.where(upa >= ch["min_area_km2"], vc, v)
    step = np.maximum(d - d[np.where(ds >= 0, ds, np.arange(ds.size))], 0.0).reshape(dem.shape)
    return flw.accuflux(np.where(dem > -9000, step / v / 3600, 0.0).astype("float64"), nodata=-1.0,
                        direction="down")


def describe(o: dict, mask, idx: int, g: dict, cfg: dict) -> dict:
    """Measured properties and response of one catchment."""
    dem, tr = g["dem"], g["tr"]
    area = float(g["upa"].flat[idx])
    z0 = float(dem.flat[idx])
    d = np.where(mask, g["dist"] - g["dist"].flat[idx], -1.0)
    far = int(np.argmax(d))
    length = float(d.flat[far]) / 1000
    path = [far]
    while path[-1] != idx:
        path.append(int(g["flw"].idxs_ds[path[-1]]))
    pz, pd = g["z"].flat[path], d.flat[path]
    at = lambda f: float(np.interp(f * d.flat[far], pd[::-1], pz[::-1]))  # noqa: E731
    ch_slope = max((at(0.85) - at(0.10)) / (750 * length), 1e-4)
    land_slope = float(g["slope"][mask].mean())
    cn, sealed = g["cn"][mask], g["sealed"][mask]
    tt = np.maximum(g["hours"][mask] - g["hours"].flat[idx], 0)
    t_vel = float(np.percentile(tt, 99))  # 99%: a few cells on flat ground should not set Tc

    def cn_state(wet):  # catchment mean, sealed ground included
        return float((hy.cn_for(cn, wet) * (1 - sealed) + hy.SEALED_CN * sealed).mean())

    cn_mean = cn_state(0.0)
    tcs = hy.tc_all(area, length, ch_slope, land_slope, float(dem[mask].mean()) - z0, cn_mean, t_vel)
    tcs = {k: float(v) for k, v in tcs.items()}
    tc = float(np.median(list(tcs.values())))
    zone = np.minimum((tt / t_vel * ZONES).astype(int), ZONES - 1)
    values = np.union1d(cn, [hy.SEALED_CN])
    zones = np.zeros((ZONES, len(values)))
    np.add.at(zones, (zone, np.searchsorted(values, cn)), (1 - sealed) / cn.size)
    np.add.at(zones, (zone, len(values) - 1), sealed / cn.size)
    rr, cc = np.nonzero(mask)
    lon, lat = tr.c + (cc + 0.5) * tr.a, tr.f + (rr + 0.5) * tr.e
    points = []
    for b in range(hy.BANDS):
        sel = zone * hy.BANDS // ZONES == b
        points.append([round(float(lat[sel].mean()), 3), round(float(lon[sel].mean()), 3)])
    cover, group = g["cover"][mask], g["group"][mask]
    c = {
        "id": o["id"], "name": o["name"], "name_checked": o.get("name_checked", True),
        "part_of": o.get("part_of"),
        "outlet": [round(tr.f + (idx // dem.shape[1] + 0.5) * tr.e, 5),
                   round(tr.c + (idx % dem.shape[1] + 0.5) * tr.a, 5)],
        "area_km2": round(area, 1), "longest_path_km": round(length, 1),
        "channel_slope": round(ch_slope, 5), "land_slope": round(land_slope, 4),
        "relief_m": round(float(np.percentile(dem[mask], 99.9)) - z0),
        "built_up": round(float((cover == 50).mean()), 3), "trees": round(float((cover == 10).mean()), 3),
        "soil_groups": {k: round(float((group == i).mean()), 3) for i, k in enumerate("ABCD")},
        "sealed": round(float(sealed.mean()), 3),
        "cn": {"dry": round(cn_state(-1.0), 1), "normal": round(cn_mean, 1), "wet": round(cn_state(1.0), 1)},
        "tc_methods_h": {k: round(v, 1) for k, v in tcs.items()},
        "tc_h": round(tc, 2), "tc_range_h": [round(min(tcs.values()), 2), round(max(tcs.values()), 2)],
        "lag_h": round(0.6 * tc, 2),
        "band_points": points, "cn_values": [float(v) for v in values],
        "zones": [[round(float(x), 5) for x in row] for row in zones],
    }
    c.update(response(c, cfg))
    return c


def response(c: dict, cfg: dict) -> dict:
    idf, states = cfg["idf"], {"dry": -1.0, "normal": 0.0, "wet": 1.0}
    area = c["area_km2"]
    lo, hi = c["tc_range_h"]
    peaks = {str(t): {s: round(hy.design_peak(c, idf, t, w)) for s, w in states.items()}
             for t in (2, 5, 10, 20, 25, 50, 100)}
    p25 = hy.storm(idf, area, 24, 25)
    vol = {s: float(hy.hydrograph(c, p25, w).sum()) * hy.STEP_H * 3600 / (area * 1e3) / p25.sum()
           for s, w in states.items()}
    levels = {lv: round(hy.design_peak(c, idf, t, 0.0), 1) for lv, t in cfg["levels"].items()}
    thr = {lv: {str(h): {s: round(hy.rain_threshold(c, idf, h, q, w)) for s, w in states.items()}
                for h in cfg["durations_h"]} for lv, q in levels.items()}
    # the same 80 mm in 6 hours on every catchment, then the same volume on one third of the travel time
    test = hy.storm(idf, area, 6, 10)
    test = test / test.sum() * 80
    q80, t80 = hy.peak(c, test, 0.0)
    share = [sum(sum(r) for i, r in enumerate(c["zones"]) if i * hy.BANDS // len(c["zones"]) == b)
             for b in range(hy.BANDS)]
    place = {}
    for b, nm in enumerate(("lower", "middle", "upper")):
        rain = np.zeros((hy.BANDS, len(test)))
        rain[b] = 80 / test.sum() * test
        q, t = hy.peak(c, rain, 0.0)
        place[nm] = {"area_share": round(share[b], 2), "peak_m3s": round(q), "hours_to_peak": t}
    return {
        "design_peaks_m3s": peaks,
        "peak_25yr_tc_range_m3s": [round(hy.design_peak(c, idf, 25, 0.0, x)) for x in (hi, lo)],
        "runoff_coefficient_25yr": {s: round(v, 2) for s, v in vol.items()},
        "level_flows_m3s": levels, "rain_thresholds_mm": thr,
        "same_storm_80mm_6h": {"peak_m3s": round(q80), "per_km2": round(q80 / area, 2), "hours_to_peak": t80,
                               "by_place": place},
    }


def outline(mask, tr) -> dict:
    from rasterio.features import shapes
    from shapely.geometry import mapping, shape

    polys = [shape(s) for s, v in shapes(mask.astype("uint8"), mask=mask, transform=tr) if v]
    g = max(polys, key=lambda p: p.area).simplify(0.0008)
    m = mapping(g)
    return {"type": "Polygon", "coordinates": [[[round(x, 4), round(y, 4)] for x, y in m["coordinates"][0]]]}


def rivers(ways: list[dict], outlines: list[dict]) -> dict:
    """The mapped waterways cut at the catchment outlines, one feature per catchment, class and name."""
    import shapely
    from shapely.geometry import mapping, shape

    left = {}
    for v in ways:
        left.setdefault((v["class"], v["name"]), []).append(v["geometry"])
    left = {k: shapely.union_all(v) for k, v in left.items()}
    feats = []
    # A catchment inside another one takes its rivers first; what is left at the end is in none.
    for f in sorted(outlines, key=lambda f: f["properties"]["part_of"] is None) + [None]:
        area = f and shape(f["geometry"])
        for (cls, name), g in left.items():
            cut = g.intersection(area) if f else g
            cut = shapely.union_all([p for p in shapely.get_parts(cut) if "Line" in p.geom_type])
            if cut.is_empty:
                continue
            if f:
                left[cls, name] = g.difference(area)
            line = shapely.set_precision(cut.simplify(0.0001), 0.00001)
            props = {"catchment": f and f["properties"]["id"], "class": cls, "name": name}
            feats.append({"type": "Feature", "geometry": mapping(line), "properties": props})
    return {"type": "FeatureCollection", "features": feats}


def main(argv: list[str] | None = None) -> int:
    import pyflwdir

    p = argparse.ArgumentParser(prog="fiman.catchments.build", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out-dir", default=str(OUT))
    args = p.parse_args(argv)
    cfg = config.load_yaml(config.CONFIG_DIR / "catchments.yaml")
    dem, tr, cover, soil = load(cfg["bbox"])
    print(f"grid {dem.shape}", file=sys.stderr)
    release = overture.latest_release()
    ways = overture.waterways(cfg["bbox"], release)
    mapped = streams.cells([v["geometry"] for v in ways], dem.shape, tr) & (dem > -9000)
    # Burned terrain only steers the water; every height and slope below is from the original.
    burned = streams.burn(dem, mapped, cfg["burn_streams_m"])
    flw = pyflwdir.from_dem(burned, nodata=-9999.0, transform=tr, latlon=True, outlets="edge")
    upa, dist = flw.upstream_area("km2"), flw.stream_distance(unit="m")
    slope = smooth_slope(dem, tr)
    cn, sealed, group = curve_numbers(cover, soil, cfg)
    hours = travel_hours(flw, dem, slope, cover, upa, dist, cfg)
    g = {"dem": dem, "z": flw.dem_adjust(dem), "tr": tr, "cover": cover, "upa": upa, "dist": dist,
         "slope": slope, "cn": cn, "sealed": sealed, "group": group, "hours": hours, "flw": flw}
    out, feats = [], []
    for o in cfg["catchments"]:
        r, c = int((o["lat"] - tr.f) / tr.e), int((o["lon"] - tr.c) / tr.a)
        k = int(cfg["snap_m"] / 30)
        r0, c0 = max(r - k, 0), max(c - k, 0)
        win = upa[r0:r + k + 1, c0:c + k + 1]
        i, j = np.unravel_index(int(win.argmax()), win.shape)
        idx = int((r0 + i) * dem.shape[1] + c0 + j)
        mask = flw.basins(idxs=np.array([idx])) > 0
        edge = mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any()
        res = describe(o, mask, idx, g, cfg)
        res["cut_by_map_edge"] = bool(edge)
        out.append(res)
        feats.append({"type": "Feature", "properties": {"id": res["id"], "name": res["name"],
                      "part_of": res["part_of"]}, "geometry": outline(mask, tr)})
        print(f"{res['id']}: {res['area_km2']} km2, Tc {res['tc_h']} h {res['tc_range_h']}, CN {res['cn']}, "
              f"25-yr peak {res['design_peaks_m3s']['25']}, edge {edge}", file=sys.stderr)
    d = Path(args.out_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / "catchments.json").write_text(json.dumps({
        "method": "SCS curve number by land/soil class, roofs and paving apart, Clark unit hydrograph "
                  "on the catchment's own time-area curve; uncalibrated", "step_h": hy.STEP_H,
        "rivers": f"OpenStreetMap via Overture Maps {release}",
        "catchments": out}) + "\n",
        encoding="utf-8")
    (d / "catchments.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}) + "\n",
                                          encoding="utf-8")
    (d / "rivers.geojson").write_text(json.dumps(rivers(ways, feats)) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
