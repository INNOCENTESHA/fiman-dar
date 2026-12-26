"""The browser's live model (web/live.js) must give the same numbers as the Python model."""

import datetime as dt
import json
import shutil
import subprocess

import numpy as np
import pytest

from fiman import config
from fiman.catchments import forecast

LIVE = config.CONFIG_DIR.parent / "web" / "live.js"
NOW = dt.datetime(2026, 4, 10, 12, 20)
RUN = """
const L = require(process.argv[1]);
let s = ""; process.stdin.on("data", (d) => s += d).on("end", () => {
  const a = JSON.parse(s), r = L.assess(a.c, a.times, a.rain, a.now);
  console.log(JSON.stringify({ r, e: L.event([r]) }));
});"""

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def catchment(seed):
    rng = np.random.default_rng(seed)
    zones = rng.random((3, 15, 4))
    v = {"dry": 120, "normal": 80, "wet": 50}
    return {"id": "x", "name": "X", "units": [
                {"area_km2": 20.0 + 9 * i + 13 * seed, "tc_h": 3.3 + 2.1 * seed - 0.7 * i, "route_h": 2.6 * i,
                 "cn_values": [58.0, 71.0, 82.0, 98.0], "zones": (z / z.sum()).tolist()}
                for i, z in enumerate(zones)],
            "level_flows_m3s": {"watch": 20.0, "warning": 60.0, "evacuate": 5000.0},
            "rain_thresholds_mm": {"watch": {"6": v}}}


def both(c, rain):
    start = dt.datetime(2026, 4, 4)
    times = [start + dt.timedelta(hours=h) for h in range(rain["a"].shape[1])]
    py = forecast.assess(c, [t.isoformat() for t in times], rain, NOW)
    ms = lambda t: t.replace(tzinfo=dt.timezone.utc).timestamp() * 1000  # noqa: E731
    arg = {"c": c, "times": [ms(t) for t in times], "rain": {m: r.tolist() for m, r in rain.items()},
           "now": ms(NOW)}
    out = subprocess.run(["node", "-e", RUN, str(LIVE)], input=json.dumps(arg), capture_output=True,
                         text=True, check=True)
    return py, json.loads(out.stdout)


@pytest.mark.parametrize("seed", [0, 1, 4])
def test_browser_matches_python(seed):
    rng = np.random.default_rng(100 + seed)
    rain = {m: rng.gamma(0.15, scale, (3, 216)) for m, scale in (("a", 2.0), ("b", 9.0), ("c", 20.0))}
    py, js = both(catchment(seed), rain)
    r = js["r"]
    assert r["model"] == py["model"] and r["ground"] == py["ground"] and r["level"] == py["level"]
    assert r["thresholds_now_mm"] == py["thresholds_now_mm"]
    for m, want in py["models"].items():
        got = r["models"][m]
        assert got["peak_time_utc"] == want["peak_time_utc"]
        for k in ("peak_m3s", "rain_5day_before_mm", "event_rain_mm", "max_24h_mm"):
            assert got[k] == pytest.approx(want[k], abs=0.051)


def test_browser_asks_for_the_same_rain_places():
    points = [[-6.736, 39.22], [-6.746, 39.221], [-6.775, 39.106], [-6.98, 38.999]]
    want = sorted({forecast.rain_place({"point": p}) for p in points})
    cats = [{"units": [{"point": p} for p in points]}]
    run = ("const u=new URL(require(process.argv[1]).rainUrl(JSON.parse(process.argv[2]),null)).searchParams;"
           "console.log(JSON.stringify([u.get('latitude'),u.get('longitude')]))")
    out = subprocess.run(["node", "-e", run, str(LIVE), json.dumps(cats)],
                         capture_output=True, text=True, check=True)
    la, lo = ([float(x) for x in v.split(",")] for v in json.loads(out.stdout))
    assert sorted(zip(la, lo, strict=True)) == want and len(want) < len(points)


def test_event_follows_the_rain():
    dry = np.zeros((3, 216))
    assert both(catchment(0), {"a": dry})[1]["e"]["kind"] == "quiet"
    drizzle = dry.copy()
    drizzle[:, 156] = 1.0  # the hour ending 12:00, just before NOW
    assert both(catchment(0), {"a": drizzle})[1]["e"]["kind"] == "rain"
    later = dry.copy()
    later[:, 180:186] = 25.0
    assert both(catchment(0), {"a": later})[1]["e"]["kind"] == "coming"
    storm = dry.copy()
    storm[:, 146:154] = 25.0
    assert both(catchment(0), {"a": storm})[1]["e"]["kind"] == "flood"


def test_no_all_clear_while_the_depth_model_shows_water():
    run = ("const F = require(process.argv[1]), quiet = {kind: 'quiet', places: []};"
           "const at = (n) => F.banner(quiet, 'en', n == null ? null : {buildings: {'>=0.3m': n}});"
           "console.log(JSON.stringify([at(null), at(24), at(10962)]))")
    out = subprocess.run(["node", "-e", run, str(LIVE)], capture_output=True, text=True, check=True)
    none, few, many = json.loads(out.stdout)
    assert none["tone"] == few["tone"] == "none"
    assert many["tone"] == "rain" and "11,000 buildings" in many["lines"][0]
