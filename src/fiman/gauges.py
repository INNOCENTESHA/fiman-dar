"""River gauges with NC FIMAN-style risk ratings (Normal, Monitor, Minor, Moderate, Major) and trend.

Until physical gauges report, each gauge is a GloFAS "virtual gauge": daily river discharge
from the Copernicus Global Flood Awareness System, via the Open-Meteo Flood API (no key).
Thresholds come from the gauge's own 1984-onwards record:

    Monitor  = 95th percentile of daily discharge
    Minor    = 2-year return period of annual maxima   (GloFAS convention)
    Moderate = 5-year return period
    Major    = 20-year return period

    python -m fiman.gauges --out web/data/gauges.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

import numpy as np
import requests

from fiman import config

FLOOD_API = "https://flood-api.open-meteo.com/v1/flood"
LEVELS = ("normal", "monitor", "minor", "moderate", "major")
TO_ALERT = {"minor": "watch", "moderate": "warning", "major": "evacuate"}


def gumbel_return_level(annual_max: np.ndarray, years: float) -> float:
    """Return level for a return period using a method-of-moments Gumbel fit."""
    x = annual_max[np.isfinite(annual_max)]
    mean, std = x.mean(), x.std(ddof=1)
    beta = std * np.sqrt(6) / np.pi
    mu = mean - 0.5772 * beta
    return float(mu - beta * np.log(-np.log(1 - 1 / years)))


def thresholds(dates: list[str], q: list[float | None]) -> dict[str, float]:
    arr = np.array([np.nan if v is None else v for v in q], dtype=float)
    years = np.array([d[:4] for d in dates])
    annual = np.array([np.nanmax(arr[years == y]) for y in np.unique(years)
                       if np.isfinite(arr[years == y]).sum() > 300])
    return {
        "monitor": round(float(np.nanpercentile(arr, 95)), 2),
        "minor": round(gumbel_return_level(annual, 2), 2),
        "moderate": round(gumbel_return_level(annual, 5), 2),
        "major": round(gumbel_return_level(annual, 20), 2),
    }


def level(value: float | None, th: dict[str, float]) -> str | None:
    if value is None or not np.isfinite(value):
        return None
    out = "normal"
    for name in LEVELS[1:]:
        if value >= th[name]:
            out = name
    return out


def trend(today: float | None, yesterday: float | None, tolerance: float = 0.05) -> str | None:
    if today is None or yesterday is None:
        return None
    if today > yesterday * (1 + tolerance):
        return "rising"
    if today < yesterday * (1 - tolerance):
        return "falling"
    return "constant"


def fetch(gauges: list[dict], tries: int = 4, **params) -> list[dict]:
    """Daily discharge for all gauges in one request (Open-Meteo takes lists of coordinates)."""
    query = {"latitude": ",".join(str(g["lat"]) for g in gauges),
             "longitude": ",".join(str(g["lon"]) for g in gauges),
             "daily": "river_discharge", **params}
    for attempt in range(tries):
        try:
            r = requests.get(FLOOD_API, params=query, timeout=180)
            r.raise_for_status()
            data = r.json()
            return [d["daily"] for d in (data if isinstance(data, list) else [data])]
        except requests.RequestException as exc:
            if attempt == tries - 1:
                raise
            print(f"flood API retry {attempt + 1}: {exc}", file=sys.stderr)
            time.sleep(20 * (attempt + 1))
    raise AssertionError("unreachable")


def assess_gauge(g: dict, history: dict, recent: dict, today: dt.date) -> dict:
    th = thresholds(history["time"], history["river_discharge"])
    series = dict(zip(recent["time"], recent["river_discharge"], strict=True))
    t0, t1 = today.isoformat(), (today - dt.timedelta(days=1)).isoformat()
    now, before = series.get(t0), series.get(t1)
    future = [(d, v) for d, v in series.items() if d > t0 and v is not None][:7]
    peak_day, peak = max(future, key=lambda dv: dv[1]) if future else (None, None)
    return {
        **{k: g[k] for k in ("id", "name", "lon", "lat", "kind")},
        "units": "m3/s", "thresholds": th,
        "discharge": now, "level": level(now, th), "trend": trend(now, before),
        "forecast_peak": peak, "forecast_peak_day": peak_day, "forecast_level": level(peak, th),
        "series": [{"day": d, "q": v} for d, v in series.items()],
    }


GRID_DEG = 0.05  # GloFAS v4 cell size


def candidates(g: dict) -> list[tuple[float, float]]:
    """Model cells around a gauge (lat, lon), searched to find the main river channel."""
    n = int(g.get("snap_cells", 0))
    return [(round(g["lat"] + i * GRID_DEG, 4), round(g["lon"] + j * GRID_DEG, 4))
            for i in range(-n, n + 1) for j in range(-n, n + 1)]


def best_cell(cells: list[tuple[float, float]], series: list[dict]) -> int:
    """Index of the cell with the largest mean discharge (the main channel)."""
    means = [np.nanmean(np.array(s.get("river_discharge") or [np.nan], dtype=float)) for s in series]
    means = [m if np.isfinite(m) else -1.0 for m in means]
    return int(np.argmax(means))


def worst_alert(gauges: list[dict]) -> str | None:
    order = ("watch", "warning", "evacuate")
    found = [TO_ALERT[x] for g in gauges for x in (g.get("level"), g.get("forecast_level")) if x in TO_ALERT]
    return max(found, key=order.index) if found else None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.gauges", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--aoi", default="dar_es_salaam")
    p.add_argument("--out", help="write gauges.json here")
    args = p.parse_args(argv)
    aoi = config.load_aoi(args.aoi)
    today = dt.date.today()
    out = []
    gauges = aoi.get("gauges", [])
    # Snap each gauge to the wettest model cell nearby: small rivers and coarse 5 km cells
    # rarely line up, and the point as mapped may fall on a cell with no river.
    cells = [c for g in gauges for c in candidates(g)]
    recent_all = fetch([{"lat": la, "lon": lo} for la, lo in cells], past_days=14, forecast_days=10)
    model, recents, k = [], [], 0
    for g in gauges:
        n = len(candidates(g))
        i = best_cell(cells[k:k + n], recent_all[k:k + n])
        model.append({"lat": cells[k + i][0], "lon": cells[k + i][1]})
        recents.append(recent_all[k + i])
        k += n
    histories = fetch(model, start_date="1984-01-01", end_date=(today - dt.timedelta(days=60)).isoformat())
    for g, m, history, recent in zip(gauges, model, histories, recents, strict=True):
        out.append({**assess_gauge(g, history, recent, today), "model_lat": m["lat"], "model_lon": m["lon"]})
    result = {"source": "GloFAS v4 via Open-Meteo Flood API (virtual gauges, model estimates)",
              "levels": list(LEVELS), "alert_level": worst_alert(out), "gauges": out,
              "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    slim = {**result, "gauges": [{k: v for k, v in g.items() if k != "series"} for g in out]}
    json.dump(slim, sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
