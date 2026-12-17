"""Build the stage-based inundation library and its impact tables.

    python -m fiman.library --out-dir web/data/library

Steps (all in the cloud runner): Copernicus GLO-30 DEM from Planetary Computer, HAND for the
Msimbazi basin (pysheds), one flood extent per stage, then OpenStreetMap buildings, roads and
critical facilities (Overpass API) are tested against each stage.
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
from fiman.library import hand as hand_mod
from fiman.library import impacts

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


def overpass(query: str, urls: list[str], tries: int = 3) -> list[dict]:
    import requests

    last = None
    for attempt in range(tries):
        for url in urls:
            try:
                r = requests.post(url, data={"data": query}, timeout=400,
                                  headers={"User-Agent": "FIMAN-Dar/0.1 (open source flood warning)"})
                r.raise_for_status()
                return r.json()["elements"]
            except Exception as exc:  # noqa: BLE001 - try the next mirror
                last = exc
                print(f"overpass failed at {url}: {exc}", file=sys.stderr)
        time.sleep(30 * (attempt + 1))
    raise RuntimeError(f"Overpass unavailable: {last}")


def stage_polygons(hand, stage, affine, crs, simplify_m):
    from fiman.flood_mapping.pc import polygons

    mask = np.isfinite(hand) & (hand <= stage)
    return polygons(mask, affine, crs, simplify_m), float(mask.sum())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.library", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--skip-osm", action="store_true", help="only the flood extents, no impacts")
    args = p.parse_args(argv)

    from pyproj import Transformer

    cfg = config.load_yaml(config.CONFIG_DIR / "library.yaml")
    aoi = config.load_aoi(cfg["aoi"])
    b = cfg["buffer_deg"]
    w, s, e, n = aoi["bbox"]
    bbox = [w - b, s - b, e + b, n + b]
    crs, res, stages = cfg["crs"], cfg["resolution_m"], cfg["stages_m"]
    to_grid = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform
    to_wgs = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform

    dem, affine = load_dem(cfg, bbox)
    outlet = to_grid(aoi["outlet"]["lon"], aoi["outlet"]["lat"])
    h = hand_mod.compute(dem, affine, crs, outlet, res, cfg["outlet_snap_min_area_km2"],
                         cfg["stream_min_area_km2"])
    hand, basin = h["hand"], h["basin"]
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    from fiman.flood_mapping.pc import polygons

    catch = polygons(basin, affine, crs, cfg["polygon_simplify_m"] * 2)
    (out / "catchment.geojson").write_text(json.dumps(catch), encoding="utf-8")
    areas = []
    for st in stages:
        fc, cells = stage_polygons(hand, st, affine, crs, cfg["polygon_simplify_m"])
        (out / f"stage_{st:.1f}.geojson").write_text(json.dumps(fc), encoding="utf-8")
        areas.append(round(cells * res * res / 1e6, 2))
    print(f"basin {basin.sum() * res * res / 1e6:.1f} km2; areas by stage {areas}", file=sys.stderr)

    inv = ~affine

    def sample(lons, lats):
        xs, ys = to_grid(np.asarray(lons), np.asarray(lats))
        cols, rows = inv * (np.asarray(xs), np.asarray(ys))
        return impacts.flood_stage_at(hand, np.floor(rows), np.floor(cols)), xs, ys

    zero = [0] * len(stages)
    buildings, fac_counts, facilities = zero, zero, []
    roads_km, major_km = [0.0] * len(stages), [0.0] * len(stages)
    osm_ok = False
    if not args.skip_osm:
        rows_, cols_ = np.nonzero(basin)
        x0, y0 = affine * (cols_.min(), rows_.max() + 1)
        x1, y1 = affine * (cols_.max() + 1, rows_.min())
        lo0, la0 = to_wgs(x0, y0)
        lo1, la1 = to_wgs(x1, y1)
        bb = f"{la0:.5f},{lo0:.5f},{la1:.5f},{lo1:.5f}"
        urls = cfg["overpass_urls"]
        try:
            bl = overpass(f'[out:json][timeout:300];way["building"]({bb});out center qt;', urls)
            lons = [el["center"]["lon"] for el in bl if "center" in el]
            lats = [el["center"]["lat"] for el in bl if "center" in el]
            first, _, _ = sample(lons, lats)
            buildings = impacts.count_by_stage(first, stages)

            rd = overpass(f'[out:json][timeout:300];way["highway"~"^({HIGHWAYS})$"]({bb});out geom qt;', urls)
            firsts, lengths, major = [], [], []
            for el in rd:
                g = el.get("geometry") or []
                if len(g) < 2:
                    continue
                vals, xs, ys = sample([q["lon"] for q in g], [q["lat"] for q in g])
                firsts.append(vals)
                lengths.append(impacts.polyline_length_m(np.asarray(xs), np.asarray(ys)))
                major.append(el.get("tags", {}).get("highway") in cfg["major_roads"])
            rf = impacts.road_first_flood(firsts)
            lengths, major = np.asarray(lengths), np.asarray(major, dtype=bool)
            roads_km = impacts.length_by_stage(rf, lengths, stages)
            major_km = impacts.length_by_stage(np.where(major, rf, np.nan), lengths, stages)

            tags = "|".join(cfg["facility_tags"])
            fl = overpass(f'[out:json][timeout:300];nwr["amenity"~"^({tags})$"]({bb});out center qt;', urls)
            pts = [(el.get("lon") or el.get("center", {}).get("lon"),
                    el.get("lat") or el.get("center", {}).get("lat"), el.get("tags", {})) for el in fl]
            pts = [q for q in pts if q[0] is not None]
            fv, _, _ = sample([q[0] for q in pts], [q[1] for q in pts])
            fac_counts = impacts.count_by_stage(fv, stages)
            facilities = [
                {"type": "Feature",
                 "geometry": {"type": "Point", "coordinates": [round(lo, 6), round(la, 6)]},
                 "properties": {"name": t.get("name") or t.get("name:sw") or t.get("name:en") or "",
                                "amenity": t["amenity"], "floods_at_m": round(float(v), 1)}}
                for (lo, la, t), v in zip(pts, fv, strict=True) if np.isfinite(v) and v <= stages[-1]
            ]
            osm_ok = True
        except Exception as exc:  # noqa: BLE001 - publish the extents even if OSM is down
            print(f"impacts skipped: {exc}", file=sys.stderr)

    (out / "facilities.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": facilities}), encoding="utf-8")
    summary = {
        "aoi": aoi["name"],
        "method": "HAND (height above nearest drainage) from Copernicus GLO-30 DEM, 30 m, D8 (pysheds)",
        "basin_area_km2": round(float(basin.sum()) * res * res / 1e6, 1),
        "stages": impacts.stage_table(stages, areas, buildings, roads_km, major_km, fac_counts),
        "impacts_source": "OpenStreetMap contributors (ODbL)" if osm_ok else None,
        "files": {"catchment": "catchment.geojson", "facilities": "facilities.geojson",
                  "stage": "stage_{stage:.1f}.geojson"},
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
