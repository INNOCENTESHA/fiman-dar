"""Hourly satellite rain over the region for replaying past days: NOAA CMORPH, adjusted to rain gauges.

    python -m fiman.satrain 2025-04 2025-05     # writes web/rain/2025-04.json, ...
    python -m fiman.satrain 2025-04 --regions unguja pemba     # writes web/rain/unguja/2025-04.json, ...

CMORPH (8 km, every 30 minutes) joins the microwave rain estimates of several satellites. NOAA publishes
the climate record about half a year late, as open data without an account. ERA5, used for later dates,
is a weather model with cells of about 25 km that often misses short local storms.

Each file holds one month: for every cell, row by row, a flat list of hour number and mm in that hour,
dry hours left out.
"""

from __future__ import annotations

import argparse
import calendar
import datetime as dt
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

import numpy as np

from fiman import config

URL = ("https://noaa-cdr-precip-cmorph-pds.s3.amazonaws.com/data/30min/8km/"
       "{0:%Y/%m/%d}/CMORPH_V1.0_ADJ_8km-30min_{0:%Y%m%d%H}.nc")
FOLDER = config.web_folder("rain")
PAD = 0.04  # half a cell beyond the region


def pack(month: str, lat, lon, mm: np.ndarray) -> dict:
    """mm: hours x rows x columns; a missing hour is NaN."""
    missing = np.flatnonzero(~np.isfinite(mm).all(axis=(1, 2)))
    cells = np.round(np.nan_to_num(mm), 2).reshape(len(mm), -1).T
    return {"source": "NOAA CMORPH CDR, 8 km, adjusted to gauges", "month": month, "hours": len(mm),
            "missing": missing.tolist(), "lat": [round(float(v), 3) for v in lat],
            "lon": [round(float(v), 3) for v in lon],
            "rain": [[x for h in np.flatnonzero(c) for x in (int(h), round(float(c[h]), 2))] for c in cells]}


def nearest(values: list[float], x: float) -> int:
    return int(np.argmin(np.abs(np.asarray(values) - x)))


def read(points: list[tuple[float, float]], first: dt.date, last: dt.date, folder: Path = FOLDER):
    """(end of each hour, points x hours in mm) for whole days first to last, or None if a month is absent."""
    times, parts, day = [], [], first.replace(day=1)
    while day <= last:
        path = folder / f"{day:%Y-%m}.json"
        if not path.exists():
            return None
        d = json.loads(path.read_text(encoding="utf-8"))
        full = np.zeros((len(points), d["hours"]))
        for k, (la, lo) in enumerate(points):
            c = d["rain"][nearest(d["lat"], la) * len(d["lon"]) + nearest(d["lon"], lo)]
            full[k, c[::2]] = c[1::2]
        start = dt.datetime.combine(day, dt.time())
        ends = [start + dt.timedelta(hours=h + 1) for h in range(d["hours"])]
        keep = [first <= (t - dt.timedelta(hours=1)).date() <= last for t in ends]
        times += [t for t, k in zip(ends, keep, strict=True) if k]
        parts.append(full[:, keep])
        day = (day + dt.timedelta(days=32)).replace(day=1)
    return times, np.concatenate(parts, axis=1)


def download(month: str, boxes: list[list[float]], workers: int = 16) -> list[dict]:
    """The month's rain in every box. One file holds the whole world for one hour, so each is read once."""
    import netCDF4
    import requests

    session, lock = requests.Session(), Lock()
    session.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=workers, max_retries=3))

    def hour(t):
        r = session.get(URL.format(t), timeout=60)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        with lock:  # the netCDF library is not safe in several threads
            d = netCDF4.Dataset("x", memory=r.content)
            la, lo = np.array(d["lat"][:]), np.array(d["lon"][:]) % 360
            out = []
            for w, s, e, n in boxes:
                j = np.flatnonzero((la >= s - PAD) & (la <= n + PAD))
                i = np.flatnonzero((lo >= w - PAD) & (lo <= e + PAD))
                v = np.ma.filled(d["cmorph"][:, j[0]:j[-1] + 1, i[0]:i[-1] + 1].astype(float), np.nan)
                out.append((la[j], lo[i], v.mean(axis=0)))  # two rates in mm/h: their mean is the hour's rain
            d.close()
        return out

    y, m = map(int, month.split("-"))
    start = dt.datetime(y, m, 1)
    steps = [start + dt.timedelta(hours=h) for h in range(24 * calendar.monthrange(y, m)[1])]
    with ThreadPoolExecutor(workers) as pool:
        got = list(pool.map(hour, steps))
    ok = next((g for g in got if g), None)
    if ok is None:
        raise SystemExit(f"{month}: not published yet")
    return [pack(month, la, lo, np.array([g[k][2] if g else np.full(v.shape, np.nan) for g in got]))
            for k, (la, lo, v) in enumerate(ok)]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="fiman.satrain", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("months", nargs="+", help="YYYY-MM")
    p.add_argument("--regions", nargs="+", choices=config.REGIONS, default=[config.MAINLAND])
    args = p.parse_args(argv)
    for month in args.months:
        got = download(month, [config.load_aoi(r)["bbox"] for r in args.regions])
        for region, d in zip(args.regions, got, strict=True):
            if d["missing"]:  # a gap would look like dry weather, so the map uses ERA5 for such a month
                print(f"{month}: {len(d['missing'])} hours missing, not saved", file=sys.stderr)
                continue
            out = config.web_folder("rain", region)
            out.mkdir(parents=True, exist_ok=True)
            (out / f"{month}.json").write_text(json.dumps(d, separators=(",", ":")) + "\n", encoding="utf-8")
            print(f"{region} {month}: {d['hours']} hours", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
