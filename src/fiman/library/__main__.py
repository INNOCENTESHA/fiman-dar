"""Build the stage-based inundation library and its impact tables.

    python -m fiman.library --out-dir web/data/library
    python -m fiman.library --region pemba --out-dir web/data/pemba/library

Steps (all in the cloud runner): height above the nearest river for every whole river basin
(fiman.library.basins), one picture that holds the flood extents of all stages, then buildings, roads
and critical facilities (Overture Maps, or OpenStreetMap's Overpass API in tiles) are tested against each
stage, in total and per district.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

import numpy as np

from fiman import config
from fiman.library import basins, impacts, overture, prone

STEP = 25  # grey steps in the pictures, far enough apart to survive colour management in a browser
HIGHWAYS = ("motorway|trunk|primary|secondary|tertiary|unclassified|residential|service|"
            "living_street|motorway_link|trunk_link|primary_link|secondary_link|tertiary_link|track")


def load_dem(cfg: dict, bbox: list[float]):
    from fiman.flood_mapping import pc

    cat = pc.catalog()
    window = config.DateWindow(dt.date(1980, 1, 1), dt.date(2030, 1, 1))
    items = pc.search(cat, cfg["dem_collection"], bbox, window)
    ds = pc._load(items, "data", bbox, cfg["crs"], cfg["resolution_m"])
    dem = ds["data"].max("time").values.astype("float32")
    dem[dem < -100] = np.nan
    return dem, ds.odc.geobox.affine


DEADLINE = [float("inf")]  # time.monotonic() after which Overpass is no longer tried


def overpass(query: str, urls: list[str], tries: int = 3) -> list[dict]:
    import requests

    last = None
    for attempt in range(tries):
        for url in urls:
            if time.monotonic() > DEADLINE[0]:
                raise RuntimeError(f"OSM time budget used up; last error: {last}")
            try:
                r = requests.post(url, data={"data": query}, timeout=330,
                                  headers={"User-Agent": "FIMAN-Dar/0.1 (open source flood warning)"})
                r.raise_for_status()
                return r.json()["elements"]
            except Exception as exc:  # noqa: BLE001 - try the next mirror
                last = exc
                print(f"overpass failed at {url}: {exc}", file=sys.stderr)
        time.sleep(30 * (attempt + 1))
    raise RuntimeError(f"Overpass unavailable: {last}")


def tiles(bbox: tuple[float, float, float, float], n: int) -> list[str]:
    """Split (south, west, north, east) into n x n Overpass bbox strings."""
    s, w, n_, e = bbox
    dy, dx = (n_ - s) / n, (e - w) / n
    return [f"{s + i * dy:.5f},{w + j * dx:.5f},{s + (i + 1) * dy:.5f},{w + (j + 1) * dx:.5f}"
            for i in range(n) for j in range(n)]


def overpass_tiled(template: str, bbox, n: int, urls: list[str]):
    """Yield each element once, querying tile by tile so large cities stay within Overpass limits."""
    seen: set[tuple[str, int]] = set()
    for k, bb in enumerate(tiles(bbox, n)):
        els = overpass(template.format(bb=bb), urls)
        print(f"overpass tile {k + 1}/{n * n}: {len(els)} elements", file=sys.stderr)
        for el in els:
            key = (el.get("type", ""), el.get("id", 0))
            if key not in seen:
                seen.add(key)
                yield el
        time.sleep(2)  # be gentle with the shared Overpass servers


def district_polygons(bbox_str: str, levels: list[int], urls: list[str]) -> list[tuple[str, object]]:
    """Administrative areas (districts) from OSM relations, as (name, shapely geometry)."""
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union

    for level in levels:
        rels = overpass(f'[out:json][timeout:300];relation["boundary"="administrative"]'
                        f'["admin_level"="{level}"]({bbox_str});out geom;', urls)
        out = []
        for r in rels:
            lines = [LineString([(q["lon"], q["lat"]) for q in m["geometry"]])
                     for m in r.get("members", []) if m.get("type") == "way"
                     and m.get("role") in ("outer", "") and len(m.get("geometry") or []) > 1]
            geom = unary_union(list(polygonize(unary_union(lines)))) if lines else None
            name = r.get("tags", {}).get("name")
            if geom is not None and not geom.is_empty and name:
                out.append((name, geom))
        print(f"admin_level {level}: {[n for n, _ in out]}", file=sys.stderr)
        if len(out) >= 3:
            return out
    return []


def district_grid(districts, shape, affine) -> np.ndarray:
    """Raster of district index (0-based) per cell; -1 outside every district."""
    from rasterio import features

    shapes = [(g, i) for i, (_, g) in enumerate(districts)]
    return features.rasterize(shapes, out_shape=shape, transform=affine, fill=-1, dtype="int32")


def round_coords(obj, nd: int = 5):
    if isinstance(obj, float):
        return round(obj, nd)
    if isinstance(obj, list | tuple):
        return [round_coords(v, nd) for v in obj]
    if isinstance(obj, dict):
        return {k: round_coords(v, nd) for k, v in obj.items()}
    return obj


ROAD_CLASSES = set(HIGHWAYS.split("|"))


def from_overture(bbox_wsen):
    """Buildings, roads and facilities from Overture Maps (one pass, no Overpass)."""
    release = overture.latest_release()
    con = overture._connect()
    lons, lats = overture.buildings(bbox_wsen, release, con)
    road_list = overture.roads(bbox_wsen, release, con)
    pts = overture.facilities(bbox_wsen, release, con)
    credit = (f"Overture Maps {release} (OpenStreetMap contributors ODbL, Microsoft and Google "
              f"building footprints)")
    return lons, lats, road_list, pts, credit


def from_overpass(bbt, nt: int, urls: list[str], cfg: dict):
    """Same, from the Overpass API in tiles (fallback for small areas)."""
    lons, lats = [], []
    for el in overpass_tiled('[out:json][timeout:300][maxsize:1073741824];'
                             'way["building"]({bb});out center qt;', bbt, nt, urls):
        if "center" in el:
            lons.append(el["center"]["lon"])
            lats.append(el["center"]["lat"])
    road_list = []
    for el in overpass_tiled(f'[out:json][timeout:300][maxsize:1073741824];'
                             f'way["highway"~"^({HIGHWAYS})$"]({{bb}});out geom qt;', bbt, nt, urls):
        g = el.get("geometry") or []
        if len(g) > 1:
            road_list.append((el.get("tags", {}).get("highway", ""),
                              np.array([q["lon"] for q in g]), np.array([q["lat"] for q in g])))
    tags = "|".join(cfg["facility_tags"])
    s, w, n, e = bbt
    fl = overpass(f'[out:json][timeout:300];nwr["amenity"~"^({tags})$"]({s},{w},{n},{e});'
                  'out center qt;', urls)
    pts = []
    for el in fl:
        lo = el.get("lon") or el.get("center", {}).get("lon")
        la = el.get("lat") or el.get("center", {}).get("lat")
        t = el.get("tags", {})
        if lo is not None:
            pts.append((lo, la, {"name": t.get("name") or t.get("name:sw") or t.get("name:en") or "",
                                 "amenity": t.get("amenity", "")}))
    return np.asarray(lons), np.asarray(lats), road_list, pts, "OpenStreetMap contributors (ODbL)"


def cell_km2(part: dict) -> np.ndarray:
    """Area of one cell in every row of a longitude-latitude grid, as a column."""
    tr = part["transform"]
    lat = tr.f + (np.arange(part["hand"].shape[0]) + 0.5) * tr.e
    return (np.cos(np.radians(lat)) * abs(tr.a * tr.e) * 111.32 * 110.6)[:, None]


def height_at(parts: list[dict], lons, lats, key: str = "hand") -> np.ndarray:
    """Height above the nearest river at the points (or another raster of the basins); NaN outside them."""
    out = np.full(np.shape(lons), np.nan, dtype="float32")
    for part in parts:
        cols, rows = ~part["transform"] * (np.asarray(lons, dtype=float), np.asarray(lats, dtype=float))
        v = impacts.flood_stage_at(part[key], np.floor(rows), np.floor(cols))
        out = np.where(np.isfinite(v), v, out)
    return out


def first_stage(hand: np.ndarray, stages: list[float]) -> np.ndarray:
    """1 for ground under water at the first stage, 2 from the second on, and so on; 0 for dry ground."""
    k = np.searchsorted(stages, np.nan_to_num(hand, nan=np.inf)) + 1
    return np.where(k <= len(stages), k, 0).astype("uint8")


def pictures(parts: list[dict], stages: list[float], out: Path) -> list[dict]:
    """One picture per set of basins: the grey value is STEP times the first stage that floods the cell."""
    import rasterio
    from rasterio import warp

    info = []
    for part, name, cell_m in zip(parts, ("stages.png", "stages-large.png"), (40, 100), strict=False):
        _, bounds, moved = prone.web_grid(part, cell_m)
        land = moved(part["land"].astype("uint8"), warp.Resampling.nearest) > 0
        k = np.where(land, first_stage(prone.height_on(moved, part), stages), 0).astype("uint8")
        with rasterio.open(out / name, "w", driver="PNG", width=k.shape[1], height=k.shape[0], count=1,
                           dtype="uint8") as png:
            png.write(k * STEP, 1)
        info.append({"file": name, "bounds": bounds, "step": STEP})
    return info


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.library", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--region", choices=config.REGIONS, default=config.MAINLAND)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--skip-osm", action="store_true", help="only the flood extents, no impacts")
    args = p.parse_args(argv)

    from pyproj import Transformer

    cfg = config.load_yaml(config.CONFIG_DIR / "library.yaml")
    aoi = config.load_aoi(args.region)
    stages = [float(v) for v in cfg["stages_m"]]
    to_grid = Transformer.from_crs("EPSG:4326", cfg["crs"], always_xy=True).transform

    ground = basins.build(args.region)
    parts = [ground[k] for k in ("fine", "coarse") if ground[k]]
    del ground
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pics = pictures(parts, stages, out)
    size = [np.broadcast_to(cell_km2(q), q["hand"].shape) for q in parts]
    areas = [round(sum(float(a[q["hand"] <= st].sum()) for a, q in zip(size, parts, strict=True)), 2)
             for st in stages]
    basin_km2 = sum(float(a[q["land"]].sum()) for a, q in zip(size, parts, strict=True))
    print(f"basins {basin_km2:.0f} km2; areas by stage {areas}", file=sys.stderr)

    def sample(lons, lats):
        return height_at(parts, lons, lats)

    def district_of(lons, lats):
        return height_at(parts, lons, lats, "district")

    zero = [0] * len(stages)
    buildings, fac_counts, facilities = zero, zero, []
    roads_km, major_km = [0.0] * len(stages), [0.0] * len(stages)
    osm_ok = False
    credit = None
    district_rows: list[dict] = []
    if not args.skip_osm:
        corners = np.array([[q["transform"] * c for c in ((0, 0), q["hand"].shape[::-1])] for q in parts])
        (lo0, la0), (lo1, la1) = corners.min(axis=(0, 1)), corners.max(axis=(0, 1))
        bb = f"{la0:.5f},{lo0:.5f},{la1:.5f},{lo1:.5f}"
        bbt = (la0, lo0, la1, lo1)
        urls = cfg["overpass_urls"]
        nt = int(cfg.get("osm_tiles", 1))
        DEADLINE[0] = time.monotonic() + 60 * float(cfg.get("osm_time_budget_min", 90))
        try:
            districts = district_polygons(bb, cfg.get("district_admin_levels", [5, 6]), urls)
        except Exception as exc:  # noqa: BLE001 - totals still work without districts
            print(f"districts skipped: {exc}", file=sys.stderr)
            districts = []
        for q in parts:
            q["district"] = (district_grid(districts, q["hand"].shape, q["transform"]) if districts
                             else np.full(q["hand"].shape, -1, dtype="int32")).astype("float32")

        source = cfg.get("impacts_source", "overture")
        try:
            if source == "overture":
                b_lons, b_lats, road_list, pts, credit = from_overture((lo0, la0, lo1, la1))
            else:
                b_lons, b_lats, road_list, pts, credit = from_overpass(bbt, nt, urls, cfg)

            first = sample(b_lons, b_lats)
            buildings = impacts.count_by_stage(first, stages)
            b_district = district_of(b_lons, b_lats)
            del b_lons, b_lats

            firsts, lengths, major = [], [], []
            for cls, rlons, rlats in road_list:
                if cls not in ROAD_CLASSES:
                    continue
                xs, ys = to_grid(rlons, rlats)
                firsts.append(sample(rlons, rlats))
                lengths.append(impacts.polyline_length_m(np.asarray(xs), np.asarray(ys)))
                major.append(cls in cfg["major_roads"])
            del road_list
            rf = impacts.road_first_flood(firsts)
            lengths, major = np.asarray(lengths), np.asarray(major, dtype=bool)
            roads_km = impacts.length_by_stage(rf, lengths, stages)
            major_km = impacts.length_by_stage(np.where(major, rf, np.nan), lengths, stages)

            fv = sample([q[0] for q in pts], [q[1] for q in pts])
            fac_counts = impacts.count_by_stage(fv, stages)
            f_district = district_of([q[0] for q in pts], [q[1] for q in pts])
            facilities = [
                {"type": "Feature",
                 "geometry": {"type": "Point", "coordinates": [round(lo, 6), round(la, 6)]},
                 "properties": {"name": t.get("name") or "", "amenity": t["amenity"],
                                "floods_at_m": round(float(v), 1)}}
                for (lo, la, t), v in zip(pts, fv, strict=True) if np.isfinite(v) and v <= stages[-1]
            ]
            for i, (name, _) in enumerate(districts):
                if name in aoi.get("exclude_districts", []) or not any(
                        ((q["district"] == i) & q["land"]).any() for q in parts):
                    continue
                km2 = [sum(float(a[(q["district"] == i) & (q["hand"] <= st)].sum())
                           for a, q in zip(size, parts, strict=True)) for st in stages]
                district_rows.append({
                    "name": name,
                    "area_km2": [round(v, 2) for v in km2],
                    "buildings": impacts.count_by_stage(np.where(b_district == i, first, np.nan), stages),
                    "facilities": impacts.count_by_stage(np.where(f_district == i, fv, np.nan), stages),
                })
            osm_ok = True
        except Exception as exc:  # noqa: BLE001 - publish the extents even if OSM is down
            print(f"impacts skipped: {exc}", file=sys.stderr)

    (out / "facilities.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": facilities}), encoding="utf-8")
    summary = {
        "aoi": aoi["name"],
        "method": "HAND (height above nearest drainage) from Copernicus GLO-30 DEM, 30 m, D8 "
                  "(pyflwdir), with OpenStreetMap rivers and streams burned in, on whole river basins",
        "basin_area_km2": round(basin_km2, 1),
        "area_name": aoi.get("display_name", aoi["name"]),
        "stages": impacts.stage_table(stages, areas, buildings, roads_km, major_km, fac_counts),
        "districts": sorted(district_rows, key=lambda d: -d["buildings"][-1]),
        "impacts_source": credit if osm_ok else None,
        "files": {"facilities": "facilities.geojson"}, "pictures": pics,
        "caveat": "Stage = water level above the nearest channel. 30 m terrain smooths drains and "
                  "buildings; check against flood marks and refine with drone or LiDAR terrain.",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    (out / "library.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    json.dump(summary, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
