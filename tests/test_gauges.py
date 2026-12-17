import datetime as dt

import numpy as np

from fiman import gauges


def _history(years=20):
    rng = np.random.default_rng(1)
    dates, q = [], []
    d = dt.date(2000, 1, 1)
    while d.year < 2000 + years:
        dates.append(d.isoformat())
        q.append(float(rng.gamma(2, 5)))
        d += dt.timedelta(days=1)
    return dates, q


def test_thresholds_are_ordered():
    th = gauges.thresholds(*_history())
    assert th["monitor"] < th["minor"] < th["moderate"] < th["major"]


def test_gumbel_matches_known_value():
    # For a Gumbel fit the 2-year level sits just below the mean of annual maxima.
    am = np.array([100, 120, 90, 150, 110, 130, 95, 140, 105, 125], dtype=float)
    assert 105 < gauges.gumbel_return_level(am, 2) < am.mean()
    assert gauges.gumbel_return_level(am, 20) > am.max()


def test_level_trend_and_alert_mapping():
    th = {"monitor": 10, "minor": 20, "moderate": 30, "major": 50}
    assert [gauges.level(v, th) for v in (5, 12, 25, 35, 60, None)] == [
        "normal", "monitor", "minor", "moderate", "major", None]
    assert gauges.trend(11, 10) == "rising" and gauges.trend(9, 10) == "falling"
    assert gauges.trend(10.2, 10) == "constant" and gauges.trend(None, 1) is None
    both = [{"level": "minor", "forecast_level": "moderate"}, {"level": "normal"}]
    assert gauges.worst_alert(both) == "warning"
    assert gauges.worst_alert([{"level": "monitor"}]) is None


def test_assess_gauge_reads_today_and_forecast_peak():
    dates, q = _history(5)
    today = dt.date(2026, 12, 17)
    days = [(today + dt.timedelta(days=i)).isoformat() for i in range(-2, 4)]
    recent = {"time": days, "river_discharge": [5, 6, 8, 400, 20, None]}
    g = gauges.assess_gauge({"id": "x", "name": "X", "lon": 0, "lat": 0, "kind": "virtual"},
                            {"time": dates, "river_discharge": q}, recent, today)
    assert g["discharge"] == 8 and g["trend"] == "rising"
    assert g["forecast_peak"] == 400 and g["forecast_peak_day"] == days[3]
    assert g["forecast_level"] == "major" and len(g["series"]) == 6


def test_snap_picks_wettest_cell():
    from fiman.gauges import best_cell, candidates

    cells = candidates({"lat": -6.7, "lon": 38.74, "snap_cells": 1})
    assert len(cells) == 9 and (-6.7, 38.74) in cells
    series = [{"river_discharge": [0.3, 0.2]}] * 9
    series = series[:4] + [{"river_discharge": [None, None]},
                           {"river_discharge": [40.0, 60.0]}] + series[6:]
    assert best_cell(cells, series) == 5
