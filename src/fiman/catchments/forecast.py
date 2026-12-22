"""Flow forecast for each catchment from the rain on it and how wet the ground already is.

    python -m fiman.catchments.forecast --dir web/data/catchments   # writes forecast.json there

Hourly rain (Open-Meteo: ECMWF IFS, GFS, DWD ICON) is read separately for the lower, middle and
upper part of each catchment. Rain in the five days before the last 24 hours sets the soil
wetness; the last 24 hours and the next three days are turned into flow. The level compares the
median model's peak with the catchment's own 2, 5 and 20-year flows. Advisory only: it does not
feed the public alert dispatcher.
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
from fiman.catchments import hydrology as hy
from fiman.models.forecast_flood import fetch_rain

PAST_DAYS, FORECAST_DAYS, EVENT_PAST_H = 6, 3, 24


def wettest(rain, hours: int) -> float:
    """Wettest total of `hours` consecutive hours."""
    c = np.concatenate([[0.0], np.cumsum(rain)])
    return float((c[hours:] - c[:-hours]).max()) if len(rain) >= hours else float(c[-1])


def assess(c: dict, times: list[str], rain: dict[str, np.ndarray], now: dt.datetime) -> dict:
    """rain: per weather model, hourly mm for the three bands (3 x hours); times are UTC."""
    t = [dt.datetime.fromisoformat(x) for x in times]
    first = next((i for i, x in enumerate(t) if x > now - dt.timedelta(hours=EVENT_PAST_H)), 0)
    share = np.array([sum(sum(r) for i, r in enumerate(c["zones"]) if i * hy.BANDS // len(c["zones"]) == b)
                      for b in range(hy.BANDS)])
    per = int(1 / hy.STEP_H)
    models = {}
    for m, bands in rain.items():
        mean = share @ bands / share.sum()
        before = float(mean[max(0, first - 120):first].sum())
        wet = hy.wetness(before)
        q, h = hy.peak(c, np.repeat(bands[:, first:], per, axis=1) / per, wet)
        # Open-Meteo stamps each hour's rain at the end of that hour
        when = t[first] - dt.timedelta(hours=1) + dt.timedelta(hours=h)
        models[m] = {"rain_5day_before_mm": round(before, 1), "wetness": round(wet, 2),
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
    p.add_argument("--dir", default=str(config.CONFIG_DIR.parent / "web" / "data" / "catchments"))
    args = p.parse_args(argv)
    d = Path(args.dir)
    cs = json.loads((d / "catchments.json").read_text(encoding="utf-8"))["catchments"]
    points = [{"lat": la, "lon": lo} for c in cs for la, lo in c["band_points"]]
    got = fetch_rain(points, PAST_DAYS, FORECAST_DAYS)
    if not got["hourly"]:
        print("no weather model returned rain for every catchment", file=sys.stderr)
        return 1
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    out = []
    for i, c in enumerate(cs):
        rain = {m: np.nan_to_num(np.maximum(np.array(v[i * hy.BANDS:(i + 1) * hy.BANDS], dtype=float), 0))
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
