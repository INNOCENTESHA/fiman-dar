import numpy as np

from fiman.models import forecast_flood as ff


def test_tiles_cover_bbox_with_overlap():
    t = ff.tiles([38.7, -7.3, 39.6, -6.35], 3, 3, 0.02)
    assert len(t) == 9
    assert t[0]["core"][:2] == [38.7, -7.3] and t[-1]["core"][2:] == [39.6, -6.35]
    assert t[4]["domain"][0] == round(t[4]["core"][0] - 0.02, 5)
    assert t[0]["domain"][0] == 38.7  # never beyond the region


def test_grid_points_skip_excluded_boxes():
    pts = ff.grid_points([39.0, -7.0, 39.4, -6.6], 0.1, [[39.2, -6.8, 39.5, -6.5]])
    assert len(pts) == 16 - 4
    assert all(not (p["lon"] >= 39.2 and p["lat"] >= -6.8) for p in pts)


def test_rolling_max_finds_wettest_day():
    v = np.zeros((2, 72))
    v[1, 30:40] = 5.0
    assert ff.rolling_max(v) == 50.0
    assert ff.rolling_max(np.zeros((1, 0))) == 0.0


def test_tile_rain_uses_middle_model():
    rain = {"times": ["t0", "t1"], "points": [{"lon": 39.1, "lat": -6.8}, {"lon": 39.5, "lat": -6.5}],
            "hourly": {"a": [[1, 1], [9, 9]], "b": [[5, 5], [0, 0]], "c": [[20, 20], [0, 0]]}}
    model, rates = ff.tile_rain(rain, [39.0, -6.9, 39.2, -6.7])
    assert model == "b" and rates == [5.0, 5.0]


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
