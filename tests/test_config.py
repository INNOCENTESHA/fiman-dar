import datetime as dt

import pytest

from fiman import config


def test_baseline_uses_previous_dry_season_for_masika_event():
    w = config.dry_season_baseline(dt.date(2024, 4, 18))
    assert (w.start, w.end) == (dt.date(2023, 6, 1), dt.date(2023, 10, 1))


def test_baseline_uses_same_year_after_dry_season():
    w = config.dry_season_baseline(dt.date(2024, 11, 5))
    assert (w.start, w.end) == (dt.date(2024, 6, 1), dt.date(2024, 10, 1))


def test_latest_window_is_inclusive_of_today():
    w = config.latest_event_window(dt.date(2026, 12, 17), 12)
    assert w.as_ee() == ("2026-12-05", "2026-12-18")


def test_window_rejects_reversed_dates():
    with pytest.raises(ValueError):
        config.DateWindow(dt.date(2024, 5, 1), dt.date(2024, 4, 1))


def test_configs_load():
    aoi = config.load_aoi("msimbazi")
    west, south, east, north = aoi["bbox"]
    assert west < aoi["outlet"]["lon"] < east and south < aoi["outlet"]["lat"] < north
    for h in aoi["hotspots"]:
        assert west < h["lon"] < east and south < h["lat"] < north
    cfg = config.load_flood_config()
    assert cfg["detection"]["diff_threshold_db"] < 0


def test_regional_aoi_is_consistent():
    aoi = config.load_aoi("dar_es_salaam")
    w, s, e, n = aoi["bbox"]
    zones = config.load_yaml(config.CONFIG_DIR / "alerts" / "thresholds.yaml")["zones"]
    assert aoi["alert_zone"] in zones
    for group in ("hotspots", "rain_points", "gauges"):
        for p in aoi[group]:
            assert w <= p["lon"] <= e and s <= p["lat"] <= n, (group, p["name"])
