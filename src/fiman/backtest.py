"""Back-test the rainfall alert thresholds against past rainfall (ERA5 reanalysis).

For every day we take the wettest 24-hour total (rolling window ending that day) at any of
the catchment rain points, apply the 24 h rainfall thresholds, and report how often each
alert level would have been issued and which were the wettest days. Compare the list with
known flood dates (TMA, news, Ramani Huria) to judge false alarms and misses.

ERA5 is a ~25 km reanalysis: it smooths out local downpours, so real station totals on
the wettest days are often higher. Treat the counts as a lower bound.

    python -m fiman.backtest --start 2015-01-01 --end 2025-12-31 --out backtest.md
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from collections import Counter, defaultdict
from pathlib import Path

import requests

from fiman import config
from fiman.alerts.evaluate import ORDER, level_for

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"


def fetch_hourly(points: list[dict], start: str, end: str, timeout: int = 120) -> list[dict]:
    params = {
        "latitude": ",".join(str(p["lat"]) for p in points),
        "longitude": ",".join(str(p["lon"]) for p in points),
        "start_date": start,
        "end_date": end,
        "hourly": "precipitation",
        "timezone": "Africa/Dar_es_Salaam",
    }
    resp = requests.get(ARCHIVE_URL, params=params, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    return data if isinstance(data, list) else [data]


def daily_max_24h(times: list[str], values: list[float | None]) -> dict[str, float]:
    """For each day, the largest 24 h rolling total whose window ends on that day."""
    out: dict[str, float] = {}
    window: list[float] = []
    total = 0.0
    for t, v in zip(times, values, strict=True):
        v = max(v or 0.0, 0.0)
        window.append(v)
        total += v
        if len(window) > 24:
            total -= window.pop(0)
        day = t[:10]
        if len(window) == 24 or day not in out:
            out[day] = max(out.get(day, 0.0), round(total, 1))
    return out


def combine(responses: list[dict], points: list[dict]) -> dict[str, tuple[float, str]]:
    """Per day: (wettest 24 h total over all points, point name)."""
    best: dict[str, tuple[float, str]] = {}
    for point, res in zip(points, responses, strict=True):
        h = res["hourly"]
        for day, mm in daily_max_24h(h["time"], h["precipitation"]).items():
            if day not in best or mm > best[day][0]:
                best[day] = (mm, point["name"])
    return best


def events(days: dict[str, tuple[float, str]], thresholds: dict) -> list[dict]:
    """Group consecutive alert days into events, keeping the highest level and peak."""
    out: list[dict] = []
    prev: dt.date | None = None
    for day in sorted(days):
        mm, point = days[day]
        level = level_for(thresholds, mm)
        d = dt.date.fromisoformat(day)
        if level is None:
            prev = None
            continue
        if prev is not None and (d - prev).days == 1 and out:
            ev = out[-1]
            ev["end"] = day
            if ORDER.index(level) > ORDER.index(ev["level"]):
                ev["level"] = level
            if mm > ev["peak_mm"]:
                ev.update(peak_mm=mm, peak_day=day, point=point)
        else:
            out.append({"start": day, "end": day, "level": level,
                        "peak_mm": mm, "peak_day": day, "point": point})
        prev = d
    return out


def summarise(days: dict[str, tuple[float, str]], thresholds: dict, top: int = 15) -> dict:
    evs = events(days, thresholds)
    years = sorted({d[:4] for d in days})
    per_year: dict[str, Counter] = defaultdict(Counter)
    for ev in evs:
        per_year[ev["start"][:4]][ev["level"]] += 1
    n_years = len(years) or 1
    wettest = sorted(days.items(), key=lambda kv: kv[1][0], reverse=True)[:top]
    return {
        "period": [min(days), max(days)] if days else None,
        "thresholds_mm_24h": thresholds,
        "events": evs,
        "events_per_year": {lv: round(sum(c[lv] for c in per_year.values()) / n_years, 1)
                            for lv in ORDER},
        "per_year": {y: {lv: per_year[y][lv] for lv in ORDER} for y in years},
        "wettest_days": [{"day": d, "mm": mm, "point": p, "level": level_for(thresholds, mm)}
                         for d, (mm, p) in wettest],
    }


def to_markdown(s: dict) -> str:
    th = s["thresholds_mm_24h"]
    lines = [
        f"## Alert threshold back-test, {s['period'][0]} to {s['period'][1]}",
        "",
        "Source: ERA5 reanalysis via Open-Meteo, wettest 24 h at any Msimbazi rain point. "
        "ERA5 under-estimates local downpours, so these counts are a lower bound.",
        "",
        "| Level | Threshold (mm / 24 h) | Events per year |",
        "|---|---|---|",
    ]
    for lv in ORDER:
        lines.append(f"| {lv} | {th[lv]} | {s['events_per_year'][lv]} |")
    lines += ["", "### Events by year", "", "| Year | " + " | ".join(ORDER) + " |",
              "|---|" + "---|" * len(ORDER)]
    for y, c in s["per_year"].items():
        lines.append(f"| {y} | " + " | ".join(str(c[lv]) for lv in ORDER) + " |")
    lines += ["", "### Wettest days", "", "| Day | mm / 24 h | Where | Level |", "|---|---|---|---|"]
    for w in s["wettest_days"]:
        lines.append(f"| {w['day']} | {w['mm']} | {w['point']} | {w['level'] or '-'} |")
    lines += ["", "Check these days against known floods. A flood on a day with no level is a "
              "miss (threshold too high); many levels without floods are false alarms."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.backtest", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--aoi", default="msimbazi")
    p.add_argument("--zone", default="msimbazi_lower")
    p.add_argument("--start", default="2015-01-01")
    p.add_argument("--end", default="2025-12-31")
    p.add_argument("--out", help="write the markdown report here")
    p.add_argument("--json", help="write the full result as JSON here")
    args = p.parse_args(argv)

    aoi = config.load_aoi(args.aoi)
    zone = config.load_yaml(config.CONFIG_DIR / "alerts" / "thresholds.yaml")["zones"][args.zone]
    points = aoi["rain_points"]
    days = combine(fetch_hourly(points, args.start, args.end), points)
    result = summarise(days, zone["rainfall_24h_mm"])
    md = to_markdown(result)
    if args.out:
        Path(args.out).write_text(md, encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
