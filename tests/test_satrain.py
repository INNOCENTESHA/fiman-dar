import datetime as dt
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from fiman import satrain

ROOT = Path(__file__).parents[1]


def month(tmp_path, name, hours, rain):
    mm = np.zeros((hours, 2, 2))
    for h, r, c, v in rain:
        mm[h, r, c] = v
    d = satrain.pack(name, [-6.9, -6.8], [39.1, 39.2], mm)
    (tmp_path / f"{name}.json").write_text(json.dumps(d))
    return d


def test_read_joins_months_and_takes_the_nearest_cell(tmp_path):
    month(tmp_path, "2025-03", 744, [(743, 1, 0, 2.5)])  # 23:00 to 24:00 on 31 March
    month(tmp_path, "2025-04", 720, [(0, 1, 0, 1.25), (5, 0, 1, 9.0)])
    times, mm = satrain.read([(-6.79, 39.12), (-6.95, 39.3)],
                             dt.date(2025, 3, 31), dt.date(2025, 4, 1), tmp_path)
    assert len(times) == mm.shape[1] == 48 and times[23] == dt.datetime(2025, 4, 1)
    assert mm[0, 23] == 2.5 and mm[0, 24] == 1.25 and mm[1, 29] == 9.0 and mm.sum() == 12.75
    assert satrain.read([(-6.8, 39.1)], dt.date(2025, 4, 1), dt.date(2025, 5, 1), tmp_path) is None


def test_missing_hours_are_reported(tmp_path):
    mm = np.zeros((720, 2, 2))
    mm[7] = np.nan
    assert satrain.pack("2025-04", [-6.9, -6.8], [39.1, 39.2], mm)["missing"] == [7]


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_browser_reads_the_same_rain(tmp_path):
    rain = [(740, 1, 0, 40.0), (741, 1, 0, 60.0)]
    months = [month(tmp_path, "2025-03", 744, rain),
              month(tmp_path, "2025-04", 720, [(3, 1, 0, 5.0), (400, 1, 0, 50.0)])]
    zones = [[1 / 15]] * 15
    unit = {"area_km2": 50.0, "tc_h": 3.0, "route_h": 0.0, "cn_values": [80.0], "zones": zones,
            "point": [-6.79, 39.11]}
    cat = {"id": "x", "name": "X", "baseflow_m3s": 1.1, "units": [unit], "level_flows_m3s": {"watch": 1e9},
           "rain_thresholds_mm": {}}
    run = ("const L=require(process.argv[1]),[c,m]=JSON.parse(process.argv[2]),t=Date.UTC(2025,3,1,12);"
           "const r=L.parseMonths([c],m,t).catchments[0];"
           "console.log(JSON.stringify({months:L.rainMonths(t),day:r.last_24h_mm,dry:r.flow[0],peak:r.peak_m3s}))")
    out = subprocess.run(["node", "-e", run, str(ROOT / "web/live.js"), json.dumps([cat, months])],
                         capture_output=True, text=True, check=True)
    got = json.loads(out.stdout)
    assert got["months"] == ["2025-03", "2025-04"] and got["day"] == 105.0
    assert got["dry"] == 1.1 and got["peak"] > 50


def test_the_published_months_are_whole():
    for path in sorted((ROOT / "web/rain").glob("*.json")):
        d = json.loads(path.read_text())
        assert d["month"] == path.stem and len(d["rain"]) == len(d["lat"]) * len(d["lon"]), path.name
        assert len(d["missing"]) < 24, path.name
