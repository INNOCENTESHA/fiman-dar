import json

import numpy as np
import pytest

from fiman.catchments import hydrology as hy
from fiman.models import forecast_flood as ff

box = pytest.importorskip("shapely.geometry").box


def test_domains_are_whole_basins_that_do_not_overlap():
    doms = ff.domains()
    assert len({d["id"] for d in doms}) == len(doms) == 8 + 3
    area = sum(d["shape"].area for d in doms)
    from shapely import union_all

    assert union_all([d["shape"].buffer(0) for d in doms]).area > 0.995 * area
    city = next(d for d in doms if d["id"] == "city")
    from shapely.geometry import Point

    assert city["shape"].contains(Point(39.2655, -6.8125)) and city["shape"].contains(Point(39.06, -6.88))
    assert not any(d["shape"].contains(Point(38.74, -6.71)) for d in doms)  # the Ruvu


def test_grid_points_skip_excluded_boxes():
    pts = ff.grid_points([39.0, -7.0, 39.4, -6.6], 0.1, [[39.2, -6.8, 39.5, -6.5]])
    assert len(pts) == 16 - 4
    assert all(not (p["lon"] >= 39.2 and p["lat"] >= -6.8) for p in pts)


def test_rolling_max_finds_wettest_day():
    v = np.zeros((2, 72))
    v[1, 30:40] = 5.0
    assert ff.rolling_max(v) == 50.0
    assert ff.rolling_max(np.zeros((1, 0))) == 0.0


def test_domain_rain_uses_middle_model():
    rain = {"times": ["t0", "t1"], "points": [{"lon": 39.1, "lat": -6.8}, {"lon": 39.5, "lat": -6.5}],
            "hourly": {"a": [[1, 1], [9, 9]], "b": [[5, 5], [0, 0]], "c": [[20, 20], [0, 0]]},
            "before_mm": {"a": [1, 9], "b": [40, 0], "c": [3, 0]}}
    assert ff.domain_rain(rain, box(39.0, -6.9, 39.2, -6.7)) == ("b", [5.0, 5.0], 40.0)
    assert ff.domain_rain(rain, box(39.40, -6.55, 39.42, -6.52))[1] == [0.0, 0.0]  # the nearest point


def test_rain_before_the_run_only_wets_the_ground():
    got = ff.split_before({"times": ["a", "b", "c"], "hourly": {"m": [[4, None, 7]]}}, 2)
    assert got == {"times": ["c"], "hourly": {"m": [[7]]}, "before_mm": {"m": [4.0]}}


def test_runoff_grows_with_wet_ground_and_paving():
    storm = [0, 20, 40, 20, 0]
    soil, half = {70.0: 1.0}, {70.0: 0.5, 98.0: 0.5}
    dry, wet = (sum(ff.runoff(storm, soil, w)) for w in (-1.0, 1.0))
    assert 0 <= dry < wet < 80
    assert sum(ff.runoff(storm, half, -1.0)) > dry
    assert all(v >= 0 for v in ff.runoff(storm, half, 0.0))
    assert ff.runoff([0.0] * 4, half, 1.0) == [0.0] * 4


def test_rain_series_and_snapshots():
    txt = ff.rain_series_file([1.0, 2.5])
    assert txt.splitlines()[1] == "3 hours" and txt.splitlines()[-1] == "0.0000 2"
    assert ff.snapshot_times(4, 24 * 3600, 6 * 3600) == [21600, 43200, 64800, 86400]
    assert ff.snapshot_times(5, 24 * 3600, 6 * 3600)[0] == 0


def test_merge_tiles_sums_regions_and_timeline():
    a = {"flooded_km2": {">=0.3m": 1.0}, "buildings": {">=0.3m": 10},
         "timeline": [{"hour": 6, "flooded_km2": {">=0.3m": 0.5}, "buildings": {">=0.3m": 2}}],
         "hotspots": [{"name": "x", "max_depth_m": 0.4}]}
    b = {"flooded_km2": {">=0.3m": 2.0}, "buildings": None,
         "timeline": [{"hour": 6, "flooded_km2": {">=0.3m": 1.5}, "buildings": None}],
         "hotspots": [{"name": "y", "max_depth_m": 1.2}]}
    m = ff.merge_tiles([a, b])
    assert m["flooded_km2"][">=0.3m"] == 3.0 and m["buildings"][">=0.3m"] == 10
    assert m["timeline"][0]["flooded_km2"][">=0.3m"] == 2.0
    assert [h["name"] for h in m["hotspots"]] == ["y", "x"]


def test_storm_is_the_same_everywhere_on_normally_wet_ground():
    lc = ff.settings()["lisflood"]
    rain = ff.storm_rain(80, lc)
    for d in ff.domains():
        model, rates, before = ff.domain_rain(rain, d["shape"])
        assert model == "storm" and sum(rates) == pytest.approx(80, abs=0.05)
        assert len(rates) == lc["run_hours"] and hy.wetness(before) == 0


def test_a_storm_without_every_basin_is_not_published(tmp_path):
    rain = {"storm_mm": 80}
    ids = [d["id"] for d in ff.domains() if d["region"] == "dar_es_salaam"]
    for i in [*ids, "pemba"]:
        r = {"tile": i, "status": "ok", "flooded_km2": {">=0.3m": 1.0}, "buildings": {">=0.3m": 2},
             "runoff_mm": 9, "runtime_s": 5, "timeline": [],
             "hotspots": [{"name": i, "max_depth_m": 0.4, "peak_time_utc": "x"}]}
        (tmp_path / f"tile_{i}.json").write_text(json.dumps(r))
        (tmp_path / f"tile_{i}.geojson").write_text(json.dumps({"features": [{"id": i}]}))
    s = ff.merge_storm(rain, tmp_path, tmp_path / "out", "dar_es_salaam")["scenarios"][0]
    assert s["flooded_km2"] == {">=0.3m": len(ids)} and s["buildings"] == {">=0.3m": 2 * len(ids)}
    (tmp_path / f"tile_{ids[0]}.json").unlink()
    with pytest.raises(RuntimeError, match=ids[0]):
        ff.merge_storm(rain, tmp_path, tmp_path / "out", "dar_es_salaam")
    # an island does not wait for the mainland, and lies in a folder of its own
    s = ff.merge_storm(rain, tmp_path, tmp_path / "out", "pemba")["scenarios"][0]
    assert s["buildings"] == {">=0.3m": 2} and (tmp_path / "out/pemba/model.json").exists()
    with pytest.raises(RuntimeError, match="unguja"):
        ff.merge_storm(rain, tmp_path, tmp_path / "out", "unguja")


def test_porous_ground_of_an_island_is_a_domain_of_its_own():
    from shapely.geometry import Point

    doms = {d["id"]: d for d in ff.domains()}
    u = doms["unguja"]
    assert u["region"] == "unguja" and u["shape"].contains(Point(39.24, -6.15))
    chwaka = Point(39.43, -6.20)  # coral rock
    rock = doms["unguja-coral"]
    assert not u["shape"].contains(chwaka) and rock["shape"].contains(chwaka) and rock["region"] == "unguja"
    assert rock["porous"] and not u["porous"] and rock["beyond"].equals(u["shape"])
    whole = json.loads((ff.config.web_folder("prone", "unguja") / "region.geojson").read_text())
    from shapely.geometry import shape

    assert u["shape"].area + rock["shape"].area == pytest.approx(shape(whole["features"][0]["geometry"]).area)
    assert not doms["pemba"]["beyond"] and doms["city"]["beyond"] is None


def test_every_region_decides_and_runs_on_its_own_rain(tmp_path, capsys):
    rain = {"times": ["2026-01-01T01:00", "2026-01-01T02:00"],
            "points": [{"lat": -6.8, "lon": 39.2, "region": "dar_es_salaam"},
                       {"lat": -6.1, "lon": 39.3, "region": "unguja"},
                       {"lat": -5.2, "lon": 39.8, "region": "pemba"}],
            "hourly": {"m": [[1, 1], [2, 2], [20, 20]]}, "before_mm": {"m": [5, 6, 60]}}
    pemba = ff.of_region(rain, "pemba")
    assert pemba["hourly"] == {"m": [[20, 20]]} and pemba["before_mm"] == {"m": [60]}
    regions = {r: ff.decide(ff.of_region(rain, r), 10) for r in ("dar_es_salaam", "unguja", "pemba")}
    rain["decision"] = {"run_model": True, "regions": regions}
    (tmp_path / "rain.json").write_text(json.dumps(rain))
    ff.main(["tiles", "--rain", str(tmp_path / "rain.json")])
    assert json.loads(capsys.readouterr().out) == ["pemba"]
    ff.main(["merge", "--rain", str(tmp_path / "rain.json"), "--out", str(tmp_path / "out")])
    quiet = json.loads((tmp_path / "out/summary.json").read_text())
    island = json.loads((tmp_path / "out/pemba/summary.json").read_text())
    assert not quiet["decision"]["run_model"] and island["decision"]["run_model"]
    assert quiet["rain"]["region"]["m"]["max"] == [1, 1] and island["rain"]["region"]["m"]["max"] == [20, 20]


def test_replays_use_each_region_own_satellite_rain():
    pts = [{"lat": -6.8, "lon": 39.2, "region": "dar_es_salaam"},
           {"lat": -5.2, "lon": 39.8, "region": "pemba"}]
    got = ff.fetch_rain(pts, 1, 1, event="2024-05-04")
    assert list(got["hourly"]) == ["cmorph"] and [len(v) for v in got["hourly"]["cmorph"]] == [48, 48]
