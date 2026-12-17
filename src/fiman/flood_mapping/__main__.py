"""Command line entry point: python -m fiman.flood_mapping ...

Examples
--------
Latest 12 days (used by the scheduled GitHub Action):
    python -m fiman.flood_mapping --latest

A past event, to validate the method (April 2024 floods):
    python -m fiman.flood_mapping --event-start 2024-04-18 --event-end 2024-05-01
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

from fiman import config
from fiman.alerts.evaluate import level_for


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fiman.flood_mapping", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--aoi", default="msimbazi", help="AOI config name in config/aoi/")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--latest", action="store_true", help="map the last --days days")
    g.add_argument("--event-start", type=config.parse_date)
    p.add_argument("--event-end", type=config.parse_date, help="exclusive end date")
    p.add_argument("--days", type=int, default=12)
    p.add_argument("--baseline-start", type=config.parse_date)
    p.add_argument("--baseline-end", type=config.parse_date)
    p.add_argument("--bbox-only", action="store_true", help="skip HydroBASINS, use the bbox")
    p.add_argument("--bucket", default=os.environ.get("FIMAN_GCS_BUCKET"),
                   help="GCS bucket for outputs (env FIMAN_GCS_BUCKET)")
    p.add_argument("--no-export", action="store_true", help="print the summary only")
    return p


def resolve_windows(args, cfg) -> tuple[config.DateWindow, config.DateWindow]:
    if args.latest:
        event = config.latest_event_window(dt.date.today(), args.days)
    else:
        end = args.event_end or args.event_start + dt.timedelta(days=args.days)
        event = config.DateWindow(args.event_start, end)
    if args.baseline_start and args.baseline_end:
        baseline = config.DateWindow(args.baseline_start, args.baseline_end)
    else:
        months = tuple(cfg["baseline"]["dry_season_months"])
        baseline = config.dry_season_baseline(event.start, months)
    return event, baseline


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = config.load_flood_config()
    aoi = config.load_aoi(args.aoi)
    event, baseline = resolve_windows(args, cfg)

    from fiman.ee_auth import initialize
    from fiman.flood_mapping import basin, s1

    ee = initialize()
    if args.bbox_only:
        region, basin_note = basin.bbox_geometry(aoi, ee), "bounding box"
    else:
        region, ids = basin.basin_geometry(aoi, ee)
        basin_note = basin.describe(ids)

    if s1._s1_collection(ee, region, event, cfg).size().getInfo() == 0:
        print(f"No Sentinel-1 scenes between {event.start} and {event.end}; nothing to map.")
        return 0

    result = s1.map_flood(ee, region, event, baseline, cfg)
    summary = s1.summarise(ee, result, region, cfg)
    summary.update(
        aoi=aoi["name"],
        region=basin_note,
        event_window=[str(event.start), str(event.end)],
        baseline_window=[str(baseline.start), str(baseline.end)],
        hotspots=s1.hotspot_status(ee, result, aoi.get("hotspots", [])),
        generated_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    )
    thresholds = config.load_yaml(config.CONFIG_DIR / "alerts" / "thresholds.yaml")
    summary["alert_level"] = level_for(
        thresholds["zones"]["msimbazi_lower"]["flooded_area_km2"], summary["flooded_area_km2"]
    )

    if not args.no_export:
        if not args.bucket:
            print("error: set --bucket or FIMAN_GCS_BUCKET, or pass --no-export", file=sys.stderr)
            return 2
        from fiman.flood_mapping.export import start_exports, upload_json

        prefix = f"flood/{aoi['name']}/{event.start}_{event.end}"
        summary["export_tasks"] = start_exports(ee, result, region, args.bucket, prefix, cfg)
        summary["outputs"] = {
            "raster_cog": f"gs://{args.bucket}/{prefix}/flood_extent.tif",
            "vector_geojson": f"gs://{args.bucket}/{prefix}/flood_extent.geojson",
        }
        summary["outputs"]["summary"] = upload_json(args.bucket, f"{prefix}/summary.json", summary)
        upload_json(args.bucket, f"flood/{aoi['name']}/latest.json", summary)

    json.dump(summary, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
