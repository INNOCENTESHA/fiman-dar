"""Outline each catchment from open data and work out its flood response.

    python -m fiman.catchments.build        # writes web/data/catchments/
    python -m fiman.catchments.build --region pemba        # writes web/data/pemba/catchments/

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


def _ns(lat: int) -> str:
    return f"S{-lat:02d}" if lat < 0 else f"N{lat:02d}"


def dem_tiles(bbox) -> list:
    """The open GLO-30 tiles of a box."""
    import rasterio

    w, s, e, n = bbox
    names = [f"Copernicus_DSM_COG_10_{_ns(la)}_00_E{lo:03d}_00_DEM"
             for la in range(math.floor(s), math.ceil(n)) for lo in range(math.floor(w), math.ceil(e))]
    return [rasterio.open(DEM.format(x)) for x in names]


def load(bbox):
    """Terrain grid (about 30 m), and land cover and soil texture on the same grid."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.merge import merge
    from rasterio.vrt import WarpedVRT

    w, s, e, n = bbox
    dem, tr = merge(dem_tiles(bbox), bounds=bbox)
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


def measure(cells: np.ndarray, idx: int, area: float, g: dict) -> dict:
    """Shape, slopes, land and time of concentration of the ground in `cells` that drains to cell `idx`."""
    at = {k: g[k].ravel()[cells] for k in ("dem", "dist", "slope", "cn", "sealed", "hours")}
    z0 = float(g["dem"].flat[idx])
    d = at["dist"] - g["dist"].flat[idx]
    length = max(float(d.max()), 30.0) / 1000
    path = [int(cells[int(np.argmax(d))])]
    while path[-1] != idx:
        path.append(int(g["flw"].idxs_ds[path[-1]]))
    pz, pd = g["z"].flat[path][::-1], (g["dist"].flat[path] - g["dist"].flat[idx])[::-1]
    lo, hi = np.interp([100 * length, 850 * length], pd, pz)
    ch_slope = max(float(hi - lo) / (750 * length), 1e-4)
    land_slope = float(at["slope"].mean())
    cn, sealed = at["cn"], at["sealed"]
    tt = np.maximum(at["hours"] - g["hours"].flat[idx], 0)
    t_vel = max(float(np.percentile(tt, 99)), 0.05)  # 99%: a few cells on flat ground should not set Tc

    def cn_state(wet):  # mean curve number, sealed ground included
        return float((hy.cn_for(cn, wet) * (1 - sealed) + hy.SEALED_CN * sealed).mean())

    tcs = hy.tc_all(area, length, ch_slope, land_slope, float(at["dem"].mean()) - z0, cn_state(0.0), t_vel)
    tcs = {k: float(v) for k, v in tcs.items()}
    zone = np.minimum((tt / t_vel * ZONES).astype(int), ZONES - 1)
    values = np.union1d(cn, [hy.SEALED_CN])
    zones = np.zeros((ZONES, len(values)))
    np.add.at(zones, (zone, np.searchsorted(values, cn)), (1 - sealed) / cn.size)
    np.add.at(zones, (zone, len(values) - 1), sealed / cn.size)
    return {"length_km": length, "channel_slope": ch_slope, "land_slope": land_slope, "tcs": tcs,
            "tc_h": float(np.median(list(tcs.values()))), "sealed": float(sealed.mean()),
            "cn": {k: cn_state(w) for k, w in (("dry", -1.0), ("normal", 0.0), ("wet", 1.0))},
            "cn_values": values, "zones": zones}


def split(mask: np.ndarray, idx: int, area: float, g: dict, cfg: dict) -> np.ndarray:
    """Number the sub-catchments of one catchment 1, 2, ... from its outlet upstream (0 = outside).

    They start where a large enough tributary joins, and along the main river once enough land has
    been added. A piece too small to count is joined to the one it touches along the river.
    """
    s = cfg["sub_catchments"]
    least = max(area / s["at_most"], s["min_area_km2"])
    label = np.where(mask, g["flw"].subbasins_area(least)[0], 0)
    ds, upa, cell = g["flw"].idxs_ds, g["upa"], area / mask.sum()
    while True:
        cells = np.flatnonzero(label)
        ids, inv, n = np.unique(label.ravel()[cells], return_inverse=True, return_counts=True)
        # the outlet of each piece is its cell with the most land upstream
        order = np.lexsort((upa.ravel()[cells], inv))
        outlet = cells[order][np.cumsum(n) - 1]
        small = int(np.argmin(n))
        if len(ids) == 1 or n[small] * cell >= s["join_below"] * least:
            break
        if outlet[small] == idx:  # the piece at the mouth takes in the largest one that drains to it
            feeds = [i for i in range(len(ids)) if i != small and label.flat[ds[outlet[i]]] == ids[small]]
            other = max(feeds, key=lambda i: upa.flat[outlet[i]])
        else:
            other = int(np.searchsorted(ids, label.flat[ds[outlet[small]]]))
        label[label == ids[small]] = ids[other]
    out = np.zeros(label.shape, "int32")
    for k, i in enumerate(np.argsort(g["hours"].flat[outlet]), 1):
        out[label == ids[i]] = k
    return out


def units(label: np.ndarray, idx: int, area: float, g: dict) -> list[dict]:
    """Each sub-catchment's own response, and how long the river takes from it to the catchment outlet."""
    tr, width = g["tr"], label.shape[1]
    total, out = int((label > 0).sum()), []
    for k in range(1, int(label.max()) + 1):
        cells = np.flatnonzero(label == k)
        end = int(cells[np.argmax(g["upa"].ravel()[cells])])
        a = area * cells.size / total
        m = measure(cells, end, a, g)
        out.append({
            "id": k, "area_km2": round(a, 2), "tc_h": round(m["tc_h"], 2),
            "route_h": round(max(float(g["hours"].flat[end] - g["hours"].flat[idx]), 0.0), 2),
            "cn": round(m["cn"]["normal"], 1),
            "point": [round(float(tr.f + (cells // width + 0.5).mean() * tr.e), 3),
                      round(float(tr.c + (cells % width + 0.5).mean() * tr.a), 3)],
            "cn_values": [float(v) for v in m["cn_values"]],
            "zones": [[round(float(x), 5) for x in row] for row in m["zones"]],
        })
    return out


def describe(o: dict, mask, label, idx: int, g: dict, cfg: dict) -> dict:
    """Measured properties and response of one catchment."""
    dem, tr = g["dem"], g["tr"]
    area = float(g["upa"].flat[idx])
    m = measure(np.flatnonzero(mask), idx, area, g)
    tcs, tc = m["tcs"], m["tc_h"]
    cover, group = g["cover"][mask], g["group"][mask]
    c = {
        "id": o["id"], "name": o["name"], "name_sw": o.get("name_sw"),
        "name_checked": o.get("name_checked", True),
        "part_of": o.get("part_of"),
        "outlet": [round(tr.f + (idx // dem.shape[1] + 0.5) * tr.e, 5),
                   round(tr.c + (idx % dem.shape[1] + 0.5) * tr.a, 5)],
        "area_km2": round(area, 1), "longest_path_km": round(m["length_km"], 1),
        "channel_slope": round(m["channel_slope"], 5), "land_slope": round(m["land_slope"], 4),
        "relief_m": round(float(np.percentile(dem[mask], 99.9)) - float(dem.flat[idx])),
        "built_up": round(float((cover == 50).mean()), 3), "trees": round(float((cover == 10).mean()), 3),
        "soil_groups": {k: round(float((group == i).mean()), 3) for i, k in enumerate("ABCD")},
        "sealed": round(m["sealed"], 3), "cn": {k: round(v, 1) for k, v in m["cn"].items()},
        "tc_methods_h": {k: round(v, 1) for k, v in tcs.items()},
        "tc_h": round(tc, 2), "tc_range_h": [round(min(tcs.values()), 2), round(max(tcs.values()), 2)],
        "lag_h": round(0.6 * tc, 2),
        "units": units(label, idx, area, g),
    }
    known = cfg.get("local", {}).get(o["id"], {})
    if "tc_h" in known:  # local knowledge of the whole catchment's Tc rescales every travel time in it
        share, c["tc_h"], c["tc_formulas_h"] = known["tc_h"] / tc, known["tc_h"], round(tc, 2)
        c["lag_h"] = round(0.6 * c["tc_h"], 2)
        c["tc_range_h"] = [min(c["tc_range_h"][0], c["tc_h"]), max(c["tc_range_h"][1], c["tc_h"])]
        for u in c["units"]:
            u["tc_h"], u["route_h"] = round(u["tc_h"] * share, 2), round(u["route_h"] * share, 2)
    c["baseflow_m3s"] = known.get("baseflow_m3s", 0.0)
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
    # the same 80 mm in 6 hours on every catchment, then only on its lower, middle or upper part:
    # sub-catchments in order of the time their water takes to reach the outlet, cut in thirds of the area
    test = hy.storm(idf, area, 6, 10)
    test = test / test.sum() * 80
    q80, t80 = hy.peak(c, test, 0.0)
    size = np.array([u["area_km2"] for u in c["units"]])
    order = np.argsort([u["route_h"] + u["tc_h"] / 2 for u in c["units"]])
    third = np.empty(len(size), dtype=int)
    third[order] = 3 * (np.cumsum(size[order]) - size[order] / 2) / size.sum()
    place = {}
    for b, nm in enumerate(("lower", "middle", "upper")):
        q, t = hy.peak(c, np.where(third[:, None] == b, test, 0.0), 0.0)
        share = float(hy.catchment_mean(c, third == b))
        place[nm] = {"area_share": round(share, 2), "peak_m3s": round(q), "hours_to_peak": t}
    return {
        "design_peaks_m3s": peaks,
        "peak_25yr_tc_range_m3s": [round(hy.design_peak(c, idf, 25, 0.0, x / c["tc_h"])) for x in (hi, lo)],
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
            # Every point of the mapped line stays (1 m rounding), so it lies on the river of the base map.
            line = shapely.set_precision(cut, 0.00001)
            props = {"catchment": f and f["properties"]["id"], "class": cls, "name": name}
            feats.append({"type": "Feature", "geometry": mapping(line), "properties": props})
    return {"type": "FeatureCollection", "features": feats}


def main(argv: list[str] | None = None) -> int:
    import pyflwdir

    p = argparse.ArgumentParser(prog="fiman.catchments.build", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--region", choices=config.REGIONS, default=config.MAINLAND)
    p.add_argument("--out-dir")
    args = p.parse_args(argv)
    cfg = config.region_settings("catchments", args.region)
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
    out, feats, parts = [], [], []
    for o in cfg["catchments"]:
        r, c = int((o["lat"] - tr.f) / tr.e), int((o["lon"] - tr.c) / tr.a)
        k = int(cfg["snap_m"] / 30)
        r0, c0 = max(r - k, 0), max(c - k, 0)
        win = upa[r0:r + k + 1, c0:c + k + 1]
        i, j = np.unravel_index(int(win.argmax()), win.shape)
        idx = int((r0 + i) * dem.shape[1] + c0 + j)
        mask = flw.basins(idxs=np.array([idx])) > 0
        edge = mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any()
        label = split(mask, idx, float(upa.flat[idx]), g, cfg)
        res = describe(o, mask, label, idx, g, cfg)
        res["cut_by_map_edge"] = bool(edge)
        out.append(res)
        feats.append({"type": "Feature", "properties": {"id": res["id"], "name": res["name"],
                      "name_sw": res["name_sw"], "part_of": res["part_of"]}, "geometry": outline(mask, tr)})
        parts += [{"type": "Feature", "properties": {"catchment": res["id"], "unit": u["id"]},
                   "geometry": outline(label == u["id"], tr)} for u in res["units"]]
        print(f"{res['id']}: {res['area_km2']} km2, Tc {res['tc_h']} h {res['tc_range_h']}, CN {res['cn']}, "
              f"{len(res['units'])} sub-catchments, 25-yr peak {res['design_peaks_m3s']['25']}, "
              f"edge {edge}", file=sys.stderr)
    d = Path(args.out_dir or config.web_folder("catchments", args.region))
    d.mkdir(parents=True, exist_ok=True)
    (d / "catchments.json").write_text(json.dumps({
        "method": "SCS curve number by land/soil class, roofs and paving apart, and a Clark unit hydrograph "
                  "in every sub-catchment, Muskingum routing to the outlet; uncalibrated",
        "step_h": hy.STEP_H,
        "rivers": f"OpenStreetMap via Overture Maps {release}",
        "catchments": out}) + "\n",
        encoding="utf-8")
    (d / "catchments.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}) + "\n",
                                          encoding="utf-8")
    (d / "units.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": parts}) + "\n",
                                     encoding="utf-8")
    (d / "rivers.geojson").write_text(json.dumps(rivers(ways, feats)) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
