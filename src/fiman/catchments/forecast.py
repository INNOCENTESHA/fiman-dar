"""Flow forecast for each catchment from the rain on it and how wet the ground already is.

    python -m fiman.catchments.forecast --dir web/data/catchments   # writes forecast.json there

Hourly rain (Open-Meteo: ECMWF IFS, GFS, DWD ICON) is read separately for each sub-catchment. Its
rain in the five days before the last 48 hours sets its soil wetness; the last 48 hours and the next
three days are turned into flow. The level compares the median model's peak with the catchment's own
2, 5 and 20-year flows. Advisory only: it does not feed the public alert dispatcher.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
from pathlib import Path

import numpy as np

from fiman import config
from fiman.alerts.evaluate import level_for
from fiman.catchments import hydrology as hy
from fiman.models.forecast_flood import fetch_rain

PAST_DAYS, FORECAST_DAYS, EVENT_PAST_H = 7, 3, 48  # 48 h: longer than the slowest catchment


def rain_place(unit: dict) -> tuple[float, float]:
    """Where to ask for a sub-catchment's rain: its centre on a 0.05 degree grid, finer than the models'."""
    return tuple(round(math.floor(x * 20 + 0.5) / 20, 2) for x in unit["point"])


def wettest(rain, hours: int) -> float:
    """Wettest total of `hours` consecutive hours."""
    c = np.concatenate([[0.0], np.cumsum(rain)])
    return float((c[hours:] - c[:-hours]).max()) if len(rain) >= hours else float(c[-1])


def assess(c: dict, times: list[str], rain: dict[str, np.ndarray], now: dt.datetime) -> dict:
    """rain: per weather model, hourly mm (sub-catchments x hours); times are UTC."""
    t = [dt.datetime.fromisoformat(x) for x in times]
    first = next((i for i, x in enumerate(t) if x > now - dt.timedelta(hours=EVENT_PAST_H)), 0)
    per = int(1 / hy.STEP_H)
    models = {}
    for m, series in rain.items():
        mean = hy.catchment_mean(c, series)
        before = series[:, max(0, first - 120):first].sum(axis=1)
        wets = [hy.wetness(b) for b in before]
        q, h = hy.peak(c, np.repeat(series[:, first:], per, axis=1) / per, wets)
        # Open-Meteo stamps each hour's rain at the end of that hour
        when = t[first] - dt.timedelta(hours=1) + dt.timedelta(hours=h)
        models[m] = {"rain_5day_before_mm": round(float(hy.catchment_mean(c, before)), 1),
                     "wetness": round(float(hy.catchment_mean(c, wets)), 2),
                     "event_rain_mm": round(float(mean[first:].sum()), 1),
                     "max_24h_mm": round(wettest(mean[first:], 24), 1),
                     "peak_m3s": round(q, 1), "peak_time_utc": when.isoformat(timespec="minutes"),
                     "level": level_for(c["level_flows_m3s"], q)}
    order = sorted(models, key=lambda m: models[m]["peak_m3s"])
    pick = order[len(order) // 2]
    wet = models[pick]["wetness"]
    state = {lv: {h: round(_between(v, wet)) for h, v in by_h.items()}
             for lv, by_h in c["rain_thresholds_mm"].items()}
    return {"id": c["id"], "name": c["name"], "model": pick, **models[pick],
            "ground": "dry" if wet < -0.5 else "wet" if wet > 0.5 else "normal",
            "thresholds_now_mm": state, "models": models}


def _between(v: dict, wet: float) -> float:
    return v["normal"] + abs(wet) * ((v["wet"] if wet > 0 else v["dry"]) - v["normal"])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.catchments.forecast", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--region", choices=config.REGIONS, default=config.MAINLAND)
    p.add_argument("--dir")
    args = p.parse_args(argv)
    d = Path(args.dir or config.web_folder("catchments", args.region))
    cs = json.loads((d / "catchments.json").read_text(encoding="utf-8"))["catchments"]
    # Neighbouring sub-catchments in the same cell of the weather models share one request.
    places = [rain_place(u) for c in cs for u in c["units"]]
    points = sorted(set(places))
    got = fetch_rain([{"lat": la, "lon": lo} for la, lo in points], PAST_DAYS, FORECAST_DAYS)
    if not got["hourly"]:
        print("no weather model returned rain for every catchment", file=sys.stderr)
        return 1
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    out = []
    for c in cs:
        rows = [points.index(rain_place(u)) for u in c["units"]]
        rain = {m: np.nan_to_num(np.maximum(np.array([v[i] for i in rows], dtype=float), 0))
                for m, v in got["hourly"].items()}
        out.append(assess(c, got["times"], rain, now))
    res = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "source": "Open-Meteo (ECMWF IFS, GFS, ICON)", "status": "advisory, uncalibrated",
           "catchments": out}
    (d / "forecast.json").write_text(json.dumps(res) + "\n", encoding="utf-8")
    for r in out:
        print(f"{r['id']}: ground {r['ground']} ({r['rain_5day_before_mm']} mm in 5 days), peak "
              f"{r['peak_m3s']} m3/s at {r['peak_time_utc']} UTC, level {r['level']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
