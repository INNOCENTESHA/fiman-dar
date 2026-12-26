"""Rainfall forecast check using open weather models (GFS, ECMWF IFS, DWD ICON).

Forecasts come from Open-Meteo (open source, free for non-commercial use, no key).
For each model we take the wettest rolling 24-hour total across the catchment
sample points. The alert level uses the median of the models, so one outlier
model cannot trigger a warning on its own.

    python -m fiman.forecast            # print forecast.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import statistics
import sys
import time

import requests

from fiman import config
from fiman.alerts.evaluate import level_for

API_URL = "https://api.open-meteo.com/v1/forecast"
MODELS = ("gfs_seamless", "ecmwf_ifs025", "icon_seamless")


def fetch(points: list[dict], days: int = 3, timeout: int = 60, tries: int = 4) -> list[dict]:
    params = {
        "latitude": ",".join(str(p["lat"]) for p in points),
        "longitude": ",".join(str(p["lon"]) for p in points),
        "hourly": "precipitation",
        "models": ",".join(MODELS),
        "forecast_days": days,
        "timezone": "Africa/Dar_es_Salaam",
    }
    for attempt in range(tries):
        try:
            resp = requests.get(API_URL, params=params, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, list) else [data]
        except requests.RequestException as exc:  # 429 when the shared free quota is busy
            if attempt == tries - 1:
                raise
            print(f"forecast API retry {attempt + 1}: {exc}", file=sys.stderr)
            time.sleep(30 * (attempt + 1))
    raise AssertionError("unreachable")


def max_rolling_sum(values: list[float | None], window: int = 24) -> tuple[float, int]:
    """Largest sum over `window` consecutive hours and the index where it starts.

    Missing values count as 0 and small negative values (interpolation noise) as 0.
    """
    clean = [max(v, 0.0) if v is not None else 0.0 for v in values]
    if not clean:
        return 0.0, 0
    window = min(window, len(clean))
    best = cur = sum(clean[:window])
    best_i = 0
    for i in range(window, len(clean)):
        cur += clean[i] - clean[i - window]
        if cur > best:
            best, best_i = cur, i - window + 1
    return round(best, 1), best_i


def assess(responses: list[dict], points: list[dict], thresholds: dict) -> dict:
    per_model = {}
    per_point = []
    for point, res in zip(points, responses, strict=True):
        hourly = res.get("hourly", {})
        models = {m: max_rolling_sum(hourly[f"precipitation_{m}"])[0]
                  for m in MODELS if f"precipitation_{m}" in hourly}
        per_point.append({"name": point["name"], "lon": point["lon"], "lat": point["lat"],
                          "rain_24h_mm": models,
                          "median_24h_mm": round(statistics.median(models.values()), 1) if models else None})
    for model in MODELS:
        key = f"precipitation_{model}"
        worst = {"rain_24h_mm": 0.0, "point": None, "starts": None}
        for point, res in zip(points, responses, strict=True):
            hourly = res.get("hourly", {})
            if key not in hourly:
                continue
            total, i = max_rolling_sum(hourly[key])
            if total > worst["rain_24h_mm"] or worst["point"] is None:
                worst = {"rain_24h_mm": total, "point": point["name"], "starts": hourly["time"][i]}
        per_model[model] = worst
    totals = [m["rain_24h_mm"] for m in per_model.values() if m["point"] is not None]
    consensus = round(statistics.median(totals), 1) if totals else None
    return {
        "models": per_model,
        "points": per_point,
        "consensus_rain_24h_mm": consensus,
        "max_rain_24h_mm": max(totals) if totals else None,
        "alert_level": level_for(thresholds, consensus),
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.forecast", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--aoi", default="dar_es_salaam")
    p.add_argument("--zone", help="alert zone; default: the one of the area, if it has one")
    p.add_argument("--days", type=int, default=3)
    p.add_argument("--bucket", default=os.environ.get("FIMAN_GCS_BUCKET"),
                   help="also upload to gs://BUCKET/forecast/AOI/latest.json")
    p.add_argument("--out", help="also write the result to this file (e.g. web/data/forecast.json)")
    args = p.parse_args(argv)

    aoi = config.load_aoi(args.aoi)
    thresholds = config.load_yaml(config.CONFIG_DIR / "alerts" / "thresholds.yaml")
    # The islands have no alert zone: their levels are not agreed with anyone yet, so only the rain is given.
    args.zone = args.zone or aoi.get("alert_zone")
    limits = thresholds["zones"][args.zone]["rainfall_24h_mm"] if args.zone else {}
    points = aoi["rain_points"]
    result = assess(fetch(points, args.days), points, limits)
    result.update(
        aoi=aoi["name"], zone=args.zone, source="Open-Meteo (GFS, ECMWF IFS, ICON)",
        generated_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    )
    if args.bucket:
        from fiman.flood_mapping.export import upload_json

        result["output"] = upload_json(args.bucket, f"forecast/{aoi['name']}/latest.json", result)
    if args.out:
        from pathlib import Path

        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    json.dump(result, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
