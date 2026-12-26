"""Where water keeps coming back: every rainy-season Sentinel-1 picture since 2015.

    python -m fiman.flood_mapping.history season 2023 --out-dir out      # October 2023 to May 2024
    python -m fiman.flood_mapping.history merge out --out-dir web/data/flood_history

Each picture is compared with the dry season (June to September) before it, from the same orbit, with the
same rules as the newest flood map (`detect.py`). For every 20 m cell the pictures that show new water are
counted, and so are the pictures that see the cell at all.

A picture is taken every 6 to 12 days, so most short floods fall between two pictures, and radar cannot see
water on roads or between buildings. A cell without water here is therefore not a safe cell.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np

from fiman import config
from fiman.flood_mapping import detect, pc

DRY_PICTURES = 10  # enough for a steady median, and it fits in a free runner's memory


def windows(season: int) -> tuple[config.DateWindow, config.DateWindow]:
    """(rainy season: October to May, dry season before it: June to September)."""
    return (config.DateWindow(dt.date(season, 10, 1), dt.date(season + 1, 6, 1)),
            config.DateWindow(dt.date(season, 6, 1), dt.date(season, 10, 1)))


def by_pass(items: list) -> dict[int, dict[str, list]]:
    """{relative orbit: {day: the pictures of that pass}}"""
    out: dict[int, dict[str, list]] = {}
    for it in items:
        orbit = out.setdefault(it.properties.get("sat:relative_orbit"), {})
        orbit.setdefault(it.datetime.date().isoformat(), []).append(it)
    return out


def season_counts(season: int, aoi: dict, cfg: dict) -> dict | None:
    c = cfg["planetary_computer"]
    res, crs, bbox = c["resolution_m"], c["crs"], aoi["bbox"]
    radius = cfg["sentinel1"]["speckle_radius_m"]
    rainy, dry = windows(season)
    cat = pc.catalog()
    wet_passes = by_pass(pc.search(cat, c["collection"], bbox, rainy))
    dry_passes = by_pass(pc.search(cat, c["collection"], bbox, dry))
    seen = flooded = grid = dem = water = None
    pictures = []
    for orbit, days in sorted(wet_passes.items()):
        if len(dry_passes.get(orbit, {})) < 3:  # too few pictures for a steady dry-season reference
            print(f"orbit {orbit}: {len(days)} pictures skipped, no dry-season reference", file=sys.stderr)
            continue
        dry_days = sorted(dry_passes[orbit])
        dry_days = dry_days[:: -(-len(dry_days) // DRY_PICTURES)]
        base = pc._load([i for d in dry_days for i in dry_passes[orbit][d]], "vv", bbox, crs, res, like=grid)
        if grid is None:
            grid = base.odc.geobox
            dem, water = ground(cat, bbox, crs, res, grid)
            seen, flooded = np.zeros((2, *grid.shape), dtype="uint8")
            keep = ~pc.exclusion_mask(aoi, grid.affine, str(grid.crs), grid.shape)
        with np.errstate(all="ignore"):
            base_db = detect.despeckle(np.nanmedian(pc._db_stack(base, "vv"), axis=0), radius, res)
        del base
        for day, items in sorted(days.items()):
            try:
                ds = pc._load(items, "vv", bbox, crs, res, like=grid)
                with np.errstate(all="ignore"):
                    db = detect.despeckle(np.nanmax(pc._db_stack(ds, "vv"), axis=0), radius, res)
            except Exception as err:  # one unreadable picture must not lose the season
                print(f"{day}: not read ({err})", file=sys.stderr)
                continue
            mask = detect.detect(db, base_db, cfg, res, dem=dem, water_occurrence=water) & keep
            seen += np.isfinite(db) & np.isfinite(base_db)
            flooded += mask
            pictures.append({"date": day, "orbit": orbit,
                             "km2": round(float(mask.sum()) * res * res / 1e6, 2),
                             "hotspots": {h["name"]: h["flooded_fraction"] for h in pc.hotspot_status(
                                 mask, grid.affine, str(grid.crs), aoi.get("hotspots", []), res)}})
            print(json.dumps(pictures[-1], ensure_ascii=False), file=sys.stderr)
    if grid is None:
        return None
    return {"season": season, "seen": seen, "flooded": flooded, "affine": np.array(grid.affine)[:6],
            "crs": str(grid.crs), "pictures": json.dumps(pictures)}


def ground(cat, bbox, crs: str, res: float, grid):
    """(ground height in m, share of the time under permanent water in %)"""
    always = config.DateWindow(dt.date(1980, 1, 1), dt.date(2030, 1, 1))
    dem = pc._load(pc.search(cat, "cop-dem-glo-30", bbox, always), "data", bbox, crs, res, like=grid)
    gsw = pc._load(pc.search(cat, "jrc-gsw", bbox, always), "occurrence", bbox, crs, res, like=grid)
    occurrence = gsw["occurrence"].max("time").values
    return dem["data"].max("time").values, np.where(occurrence > 100, 0, occurrence)  # 255 = no data


def add_up(seasons: list[dict]) -> dict:
    """Totals over the seasons; `seasons_wet` counts the seasons with water at least once."""
    first = seasons[0]
    for s in seasons[1:]:
        if s["seen"].shape != first["seen"].shape or not np.allclose(s["affine"], first["affine"]):
            raise ValueError("the seasons are not on the same grid")
    return {"seen": sum(s["seen"].astype("uint16") for s in seasons),
            "flooded": sum(s["flooded"].astype("uint16") for s in seasons),
            "seasons_wet": sum((s["flooded"] > 0).astype("uint8") for s in seasons)}


def classes(total: dict) -> np.ndarray:
    """0 no water seen, 1 seen in one season, 2 in two or three seasons, 3 in four or more."""
    return np.digitize(total["seasons_wet"], [1, 2, 4]).astype("uint8")


def merge(folder: Path, out: Path, cfg: dict) -> dict:
    from affine import Affine

    seasons = [dict(np.load(p)) for p in sorted(folder.rglob("season-*.npz"))]
    if not seasons:
        raise SystemExit("no seasons to merge")
    total, affine, crs = add_up(seasons), Affine(*seasons[0]["affine"]), str(seasons[0]["crs"])
    res, cls = cfg["planetary_computer"]["resolution_m"], classes(total)
    features = []
    for k in (1, 2, 3):
        part = pc.polygons(detect.remove_small(cls == k, 4), affine, crs,
                           cfg["planetary_computer"]["polygon_simplify_m"])["features"]
        for f in part:
            f["properties"]["class"] = k
        features += part
    pictures = sorted((p for s in seasons for p in json.loads(str(s["pictures"]))), key=lambda p: p["date"])
    summary = {"source": "Sentinel-1 RTC via Microsoft Planetary Computer", "pictures": pictures,
               "seasons": [int(s["season"]) for s in seasons],
               "km2": {str(k): round(float((cls == k).sum()) * res * res / 1e6, 1) for k in (1, 2, 3)}}
    out.mkdir(parents=True, exist_ok=True)
    (out / "history.json").write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
    (out / "history.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": features}),
                                         encoding="utf-8")
    np.savez_compressed(out / "history.npz", **total, affine=np.array(affine)[:6], crs=crs)
    return summary


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.flood_mapping.history", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="step", required=True)
    a = sub.add_parser("season", help="count new water in one rainy season")
    a.add_argument("season", type=int, help="the year in which the season starts (October)")
    b = sub.add_parser("merge", help="add the seasons up")
    b.add_argument("folder", type=Path)
    for q in (a, b):
        q.add_argument("--out-dir", type=Path, required=True)
    a.add_argument("--region", choices=config.REGIONS, default=config.MAINLAND)
    args = p.parse_args(argv)
    cfg = config.load_flood_config()
    if args.step == "merge":
        s = merge(args.folder, args.out_dir, cfg)
        print(f"{len(s['pictures'])} pictures, {len(s['seasons'])} seasons, km2 by class {s['km2']}")
        return 0
    got = season_counts(args.season, config.load_aoi(args.region), cfg)
    if got is None:
        print(f"{args.season}: no usable pictures")
        return 0
    args.out_dir.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(args.out_dir / f"season-{args.season}.npz", **got)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
