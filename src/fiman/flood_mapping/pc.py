"""Account-free Sentinel-1 flood mapping using Microsoft Planetary Computer open data.

Uses the radiometrically terrain-corrected `sentinel-1-rtc` collection, Copernicus GLO-30
DEM and JRC Global Surface Water. Data is read straight from Azure cloud storage by the
GitHub Actions runner; nothing is stored on a personal computer. No sign-up is needed.

    python -m fiman.flood_mapping.pc --latest --out-dir web/data/flood
    python -m fiman.flood_mapping.pc --event-start 2024-05-03 --event-end 2024-05-08 --out-dir out
    python -m fiman.flood_mapping.pc --latest --print-latest-scene   # scene id only (for caching)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np

from fiman import config
from fiman.alerts.evaluate import level_for
from fiman.flood_mapping import detect

STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"


def catalog():
    import planetary_computer
    import pystac_client

    return pystac_client.Client.open(STAC_URL, modifier=planetary_computer.sign_inplace)


def search(cat, collection: str, bbox, window: config.DateWindow) -> list:
    start, end = window.start.isoformat(), (window.end - dt.timedelta(days=1)).isoformat()
    items = cat.search(collections=[collection], bbox=bbox, datetime=f"{start}/{end}").item_collection()
    return sorted(items, key=_when)


def _when(item) -> str:
    """Sort key: item time, or its start time for items that cover a period (e.g. WorldCover)."""
    if item.datetime is not None:
        return item.datetime.isoformat()
    return str(item.properties.get("start_datetime") or "")


def latest_set(items: list) -> list:
    """All tiles of the newest edition (e.g. every WorldCover 2021 tile touching the area)."""
    if not items:
        return []
    newest = max(_when(i) for i in items)[:4]
    return [i for i in items if _when(i)[:4] == newest]


def _load(items, band: str, bbox, crs: str, res: float, like=None):
    import odc.stac

    kw = {"like": like} if like is not None else {"bbox": bbox, "crs": crs, "resolution": res}
    return odc.stac.load(items, bands=[band], groupby="solar_day", resampling="bilinear", **kw)


def _db_stack(ds, band: str) -> np.ndarray:
    lin = ds[band].values.astype("float32")
    lin[(lin <= 0) | ~np.isfinite(lin)] = np.nan
    return detect.to_db(lin)


def change(cat, event_items: list, base_items: list, bbox, res: float, cfg: dict) -> tuple:
    """New water in the pictures of one pass, against the dry season.

    Returns (new water, seen by the radar in both, grid, which extra masks were used)."""
    crs = cfg["planetary_computer"]["crs"]
    ev_ds = _load(event_items, "vv", bbox, crs, res)
    base_ds = _load(base_items, "vv", bbox, crs, res, like=ev_ds)
    radius = cfg["sentinel1"]["speckle_radius_m"]
    with np.errstate(all="ignore"):
        event_db = detect.despeckle(np.nanmin(_db_stack(ev_ds, "vv"), axis=0), radius, res)
        base_db = detect.despeckle(np.nanmedian(_db_stack(base_ds, "vv"), axis=0), radius, res)

    dem = water = None
    all_time = config.DateWindow(dt.date(1980, 1, 1), dt.date(2030, 1, 1))
    dem_items = search(cat, "cop-dem-glo-30", bbox, all_time)
    if dem_items:
        dem = _load(dem_items, "data", bbox, crs, res, like=ev_ds)["data"].max("time").values
    gsw_items = search(cat, "jrc-gsw", bbox, all_time)
    if gsw_items:
        water = _load(gsw_items, "occurrence", bbox, crs, res, like=ev_ds)["occurrence"].max("time").values
        water = np.where(water > 100, 0, water)  # 255 = no data
    mask = detect.detect(event_db, base_db, cfg, res, dem=dem, water_occurrence=water)
    return (mask, np.isfinite(event_db) & np.isfinite(base_db), ev_ds.odc.geobox,
            {"dem": dem is not None, "permanent_water": water is not None})


def run(event: config.DateWindow, baseline: config.DateWindow, aoi: dict, cfg: dict) -> dict:
    pc = cfg["planetary_computer"]
    res, bbox = pc["resolution_m"], aoi["bbox"]
    cat = catalog()

    event_items = search(cat, pc["collection"], bbox, event)
    if not event_items:
        return {"status": "no_scenes"}
    orbit = event_items[-1].properties.get("sat:relative_orbit")
    same_orbit = [it for it in event_items if it.properties.get("sat:relative_orbit") == orbit]
    base_items = [it for it in search(cat, pc["collection"], bbox, baseline)
                  if it.properties.get("sat:relative_orbit") == orbit]
    if not base_items:
        return {"status": "no_baseline", "relative_orbit": orbit}

    mask, _, geobox, used = change(cat, same_orbit, base_items, bbox, res, cfg)
    mask &= ~exclusion_mask(aoi, geobox.affine, str(geobox.crs), mask.shape)
    return {
        "status": "ok",
        "mask": mask,
        "affine": geobox.affine,
        "crs": str(geobox.crs),
        "relative_orbit": orbit,
        "event_scene_times": [it.datetime.strftime("%Y-%m-%dT%H:%M:%SZ") for it in same_orbit],
        "event_scene_ids": [it.id for it in same_orbit],
        "baseline_scene_count": len(base_items),
        "masks_used": used,
    }


def exclusion_mask(aoi: dict, affine, crs: str, shape: tuple[int, int]) -> np.ndarray:
    """True for grid cells inside any of the AOI's `exclude_boxes` (lon/lat)."""
    from pyproj import Transformer

    out = np.zeros(shape, dtype=bool)
    boxes = aoi.get("exclude_boxes") or []
    if not boxes:
        return out
    to_wgs = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform
    cols, rows = np.meshgrid(np.arange(shape[1]) + 0.5, np.arange(shape[0]) + 0.5)
    lon, lat = to_wgs(*(affine * (cols, rows)))
    for w, s, e, n in boxes:
        out |= (lon >= w) & (lon <= e) & (lat >= s) & (lat <= n)
    return out


def polygons(mask: np.ndarray, affine, crs: str, simplify_m: float) -> dict:
    from pyproj import Transformer
    from rasterio import features
    from shapely.geometry import mapping, shape
    from shapely.ops import transform

    to_wgs84 = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform
    feats = []
    from fiman.smooth import smooth_polygon

    cell = abs(affine.a)
    for geom, _ in features.shapes(mask.astype("uint8"), mask=mask, transform=affine):
        raw = shape(geom)
        poly = smooth_polygon(raw, cell, simplify=min(simplify_m, cell * 0.5))
        if poly.is_empty:
            continue
        g = transform(to_wgs84, poly)
        feats.append({"type": "Feature", "properties": {"area_m2": round(raw.area)},
                      "geometry": json.loads(json.dumps(mapping(g)))})
    return {"type": "FeatureCollection", "features": feats}


def hotspot_status(mask, affine, crs: str, hotspots: list[dict], res: float,
                   buffer_m: int = 250) -> list[dict]:
    from pyproj import Transformer

    to_grid = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform
    inv = ~affine
    out = []
    for h in hotspots:
        col, row = inv * to_grid(h["lon"], h["lat"])
        frac = detect.fraction_within(mask, row, col, buffer_m / res)
        out.append({"name": h["name"], "flooded_fraction": round(frac, 3)})
    return out


def island(event: config.DateWindow, baseline: config.DateWindow, aoi: dict, cfg: dict) -> tuple[dict, list]:
    """(summary, polygons) of a whole island. Older passes fill in what the newest one missed."""
    from fiman.flood_mapping import wide

    got = wide.run(event, baseline, aoi, cfg)
    if not got["scene_times"]:
        return {"status": "no_scenes", "flooded_area_km2": None, "alert_level": None}, []
    return {
        "status": "ok", "flooded_area_km2": got["flooded_area_km2"], "seen_area_km2": got["seen_area_km2"],
        "area_km2": got["area_km2"], "event_scene_times": got["scene_times"], "alert_level": None,
        "outputs": {"vector_geojson": "flood.geojson"},
    }, got["features"]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fiman.flood_mapping.pc", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--aoi", default=config.MAINLAND)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--latest", action="store_true")
    g.add_argument("--event-start", type=config.parse_date)
    p.add_argument("--event-end", type=config.parse_date)
    p.add_argument("--days", type=int, default=12)
    p.add_argument("--out-dir", help="write latest.json and flood.geojson here")
    p.add_argument("--print-latest-scene", action="store_true",
                   help="print the newest scene id in the window and exit")
    return p


def main(argv: list[str] | None = None) -> int:
    from fiman.flood_mapping import wide

    args = build_parser().parse_args(argv)
    cfg = config.load_flood_config()
    aoi = config.load_aoi(args.aoi)
    if args.latest:
        event = config.latest_event_window(dt.date.today(), args.days)
    else:
        end = args.event_end or args.event_start + dt.timedelta(days=args.days)
        event = config.DateWindow(args.event_start, end)
    baseline = config.dry_season_baseline(event.start, tuple(cfg["baseline"]["dry_season_months"]))

    if args.print_latest_scene:
        items = search(catalog(), cfg["planetary_computer"]["collection"],
                       wide.region(aoi["name"] if aoi.get("island") else config.MAINLAND).bounds, event)
        print(items[-1].id if items else "none")
        return 0

    res = cfg["planetary_computer"]["resolution_m"]
    result, features = island(event, baseline, aoi, cfg) if aoi.get("island") else (
        run(event, baseline, aoi, cfg), None)
    summary = {
        "aoi": aoi["name"], "source": "Sentinel-1 RTC via Microsoft Planetary Computer",
        "region": "whole island" if aoi.get("island") else "bounding box",
        "event_window": [str(event.start), str(event.end)],
        "baseline_window": [str(baseline.start), str(baseline.end)], "status": result["status"],
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "exposed_population": None,
    }
    geojson = None
    if aoi.get("island"):
        summary.update(result)
        geojson = {"type": "FeatureCollection", "features": features}
    elif result["status"] == "ok":
        mask = result.pop("mask")
        affine, crs = result.pop("affine"), result.pop("crs")
        area_km2 = round(float(mask.sum()) * res * res / 1e6, 3)
        thresholds = config.load_yaml(config.CONFIG_DIR / "alerts" / "thresholds.yaml")
        zone = thresholds["zones"][aoi.get("alert_zone", "msimbazi_lower")]
        summary.update(result, flooded_area_km2=area_km2,
                       hotspots=hotspot_status(mask, affine, crs, aoi.get("hotspots", []), res),
                       alert_level=level_for(
                           zone["flooded_area_km2"], area_km2))
        # The area, hotspots and alert level above are for the city's box; the map shows whole river basins.
        mask &= wide.inside(wide.region(), affine, crs, mask.shape)
        geojson = polygons(mask, affine, crs, cfg["planetary_computer"]["polygon_simplify_m"])
        rest = wide.run(event, baseline, aoi, cfg)
        geojson["features"] += rest.pop("features")
        summary["rest_of_basins"] = rest
        summary["outputs"] = {"vector_geojson": "flood.geojson"}
    else:
        summary.update(result, flooded_area_km2=None, alert_level=None)

    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "latest.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        if geojson is not None:
            (out / "flood.geojson").write_text(json.dumps(geojson), encoding="utf-8")
    json.dump(summary, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
