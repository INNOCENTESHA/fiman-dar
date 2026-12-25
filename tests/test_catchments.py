import datetime as dt
import json

import numpy as np
import pytest

from fiman import config
from fiman.catchments import forecast
from fiman.catchments import hydrology as hy

CFG = config.load_yaml(config.CONFIG_DIR / "catchments.yaml")
IDF = CFG["idf"]


def catchment(cn=80.0, tc=6.0, area=100.0, zones=None):
    z = np.full((15, 1), 1 / 15) if zones is None else zones
    return {"id": "x", "name": "X", "area_km2": area, "units": [unit(area, tc, 0.0, [cn], z.tolist())]}


def unit(area, tc, route_h, cn_values, zones):
    return {"area_km2": area, "tc_h": tc, "route_h": route_h, "cn_values": cn_values, "zones": zones}


def test_runoff_matches_tr55_worked_value():
    # TR-55 table 2-1: 5 inches of rain on CN 80 gives 2.89 inches of runoff
    assert hy.runoff_mm(5 * 25.4, 80) / 25.4 == pytest.approx(2.89, abs=0.01)
    assert hy.runoff_mm(5, 80) == 0


def test_curve_number_moves_with_wetness():
    assert hy.cn_for(80, -1) == pytest.approx(62.7, abs=0.1)
    assert hy.cn_for(80, 1) == pytest.approx(90.2, abs=0.1)
    assert hy.cn_for(98, -1) == hy.cn_for(98, 1) == 98  # roofs and paving have no soil to dry out
    assert hy.wetness(0) == -1 and hy.wetness(44.5) == 0 and hy.wetness(200) == 1


def test_giandotti_matches_published_msimbazi_values():
    # World Bank (2016) table 3.2 and box 3.2, three Msimbazi catchments, mean height minus outlet
    for area, length, mean, z0, want in ((172.6, 25, 145, 12.8, 9.79), (51.0, 15, 83, 16, 7.80),
                                         (11.8, 7, 103, 50, 4.16)):
        assert hy.tc_giandotti(area, length, mean - z0) == pytest.approx(want, rel=0.03)


def test_growth_factor_reproduces_published_factors():
    for t, k in IDF["k"].items():
        assert hy.growth_factor(IDF, t) == pytest.approx(k, abs=0.015)


def test_storm_holds_idf_depth_and_peaks_in_the_middle():
    s = hy.storm(IDF, 1e-9, 24, 10)
    assert s.sum() == pytest.approx(hy.idf_depth(IDF, 24, 10), rel=1e-6)
    assert abs(int(np.argmax(s)) - len(s) // 2) <= 1
    assert hy.storm(IDF, 300, 24, 10).sum() < s.sum()


def test_sealed_ground_sheds_a_small_storm_that_dry_soil_soaks_up():
    c = {**catchment(), "units": [unit(100.0, 6.0, 0.0, [74.0, 98.0], [[0.8 / 15, 0.2 / 15]] * 15)]}
    rain = np.full(8, 1.25)
    q = hy.hydrograph(c, rain, -1.0)
    out_mm = q.sum() * hy.STEP_H * 3600 / (c["area_km2"] * 1e3)
    assert out_mm == pytest.approx(0.2 * float(hy.runoff_mm(10, 98)), rel=0.02) and out_mm > 0.8
    assert hy.hydrograph(catchment(74.0), rain, -1.0).max() == 0


def test_sealed_and_open_ground_average_to_the_tr55_residential_row():
    share = CFG["sealed_share"][50]
    mix = [cn * (1 - share) + hy.SEALED_CN * share for cn in CFG["curve_numbers"][50]]
    assert mix == pytest.approx([77, 85, 90, 92], abs=0.5)


def test_flow_conserves_water():
    c = catchment()
    rain = np.full(24, 5.0)
    q = hy.hydrograph(c, rain, 0.0)
    out_mm = q.sum() * hy.STEP_H * 3600 / (c["area_km2"] * 1e3)
    assert out_mm == pytest.approx(float(hy.runoff_mm(rain.sum(), 80)), rel=0.02)


def test_clark_matches_scs_unit_peak():
    # symmetric (elliptical) time-area curve, short burst: compare with qp = 0.208 A Q / Tp
    f = np.linspace(0, 1, 16)
    cum = np.where(f < 0.5, 1.414 * f**1.5, 1 - 1.414 * (1 - f) ** 1.5)
    c = catchment(cn=99.99, tc=8.0, zones=np.diff(cum)[:, None])
    d = 1.0
    q, _ = hy.peak(c, np.full(4, 2.5), 0.0)
    scs = 0.208 * c["area_km2"] * 10 / (d / 2 + 0.6 * 8.0)
    assert q == pytest.approx(scs, rel=0.1)


def test_routing_delays_the_flow_and_keeps_the_water():
    flow = np.zeros(400)
    flow[4:20] = 50.0
    for hours in (0.2, 0.5, 3.3, 12.0):
        got = hy.route(flow, hours)
        assert got.sum() == pytest.approx(flow.sum(), rel=0.001) and got.min() > -0.01 and got.max() <= 50.01
        k = np.arange(400)
        assert ((got - flow) * k).sum() / flow.sum() * hy.STEP_H == pytest.approx(hours, rel=0.01)
    assert hy.route(flow, 0.0) is flow


def test_peak_depends_on_wetness_shape_and_storm_place():
    z = np.full((15, 1), 1 / 15).tolist()
    c = {**catchment(), "units": [unit(40.0, 3.0, 0.0, [80.0], z), unit(60.0, 4.0, 3.0, [80.0], z)]}
    s = hy.storm(IDF, 100, 6, 10)
    dry, normal, wet = (hy.peak(c, s, w)[0] for w in (-1, 0, 1))
    assert dry < normal < wet
    assert hy.peak(c, s, 0.0, scale=0.5)[0] > normal
    low, up = np.zeros((2, len(s))), np.zeros((2, len(s)))
    low[0], up[1] = s, s
    assert hy.peak(c, up, 0.0)[1] > hy.peak(c, low, 0.0)[1]


def test_threshold_reaches_the_flow_and_falls_when_wet():
    c = catchment()
    q = hy.design_peak(c, IDF, 2)
    normal = hy.rain_threshold(c, IDF, 6, q, 0.0)
    shape = hy.storm(IDF, 100, 6, 10)
    assert hy.peak(c, shape / shape.sum() * normal, 0.0)[0] == pytest.approx(q, rel=0.01)
    assert hy.rain_threshold(c, IDF, 6, q, 1.0) < normal < hy.rain_threshold(c, IDF, 6, q, -1.0)


def test_forecast_uses_earlier_rain_as_wetness_only():
    c = catchment()
    c["level_flows_m3s"] = {"watch": 20, "warning": 80, "evacuate": 400}
    c["rain_thresholds_mm"] = {"watch": {"6": {"dry": 90, "normal": 60, "wet": 40}}}
    start = dt.datetime(2026, 4, 1)
    times = [(start + dt.timedelta(hours=k)).isoformat() for k in range(216)]
    now = start + dt.timedelta(hours=144)
    storm = np.zeros((1, 216))
    storm[:, 150:156] = 12
    wet = storm.copy()
    wet[:, 40:80] = 2.5
    a = forecast.assess(c, times, {"m": storm}, now)
    b = forecast.assess(c, times, {"m": wet}, now)
    assert a["ground"] == "dry" and b["ground"] == "wet"
    assert a["event_rain_mm"] == b["event_rain_mm"] == 72
    assert b["peak_m3s"] > a["peak_m3s"]
    assert a["thresholds_now_mm"]["watch"]["6"] == 90 and b["thresholds_now_mm"]["watch"]["6"] == 40
    assert a["peak_time_utc"] > times[150]
    json.dumps(b)


def test_each_sub_catchment_keeps_its_own_wetness():
    z = np.full((15, 1), 1 / 15).tolist()
    c = {**catchment(), "units": [unit(50.0, 3.0, 0.0, [80.0], z), unit(50.0, 3.0, 0.0, [80.0], z)],
         "level_flows_m3s": {"watch": 1e9}, "rain_thresholds_mm": {}}
    start = dt.datetime(2026, 4, 1)
    times = [(start + dt.timedelta(hours=k)).isoformat() for k in range(216)]
    now = start + dt.timedelta(hours=144)
    rain = np.zeros((2, 216))
    rain[0, 40:80] = 2.5  # earlier rain on the first one only
    on_wet, on_dry = rain.copy(), rain.copy()
    on_wet[0, 150:156] = on_dry[1, 150:156] = 12
    a, b = (forecast.assess(c, times, {"m": r}, now) for r in (on_wet, on_dry))
    assert a["event_rain_mm"] == b["event_rain_mm"] and a["wetness"] == b["wetness"] == 0
    assert a["peak_m3s"] > 2 * b["peak_m3s"]


def test_flow_between_floods_is_added_to_the_peak():
    c = catchment()
    s = hy.storm(IDF, 100, 24, 10)
    assert hy.peak({**c, "baseflow_m3s": 1.1}, s, 0.0)[0] == pytest.approx(hy.peak(c, s, 0.0)[0] + 1.1)


def test_config_is_complete():
    ids = [c["id"] for c in CFG["catchments"]]
    assert len(ids) == len(set(ids))
    w, s, e, n = CFG["bbox"]
    assert all(w < c["lon"] < e and s < c["lat"] < n for c in CFG["catchments"])
    assert all(len(v) == 4 for v in CFG["curve_numbers"].values())


def test_rivers_keep_every_bend_of_the_mapped_line():
    shapely = pytest.importorskip("shapely")
    pytest.importorskip("rasterio")
    from fiman.catchments import build

    bends = [(39.2, -6.8), (39.20005, -6.80006), (39.2002, -6.80001), (39.2003, -6.8001)]  # 6 to 17 m apart
    fc = build.rivers([{"class": "river", "name": None, "geometry": shapely.LineString(bends)}], [])
    drawn = shapely.geometry.shape(fc["features"][0]["geometry"])
    assert shapely.get_coordinates(drawn) == pytest.approx(np.array(bends), abs=6e-6)


def test_rivers_are_cut_at_the_inner_catchment_first():
    shapely = pytest.importorskip("shapely")
    pytest.importorskip("rasterio")
    from fiman.catchments import build

    box = lambda *b: shapely.geometry.mapping(shapely.box(*b))  # noqa: E731
    outlines = [{"properties": {"id": "whole", "part_of": None}, "geometry": box(0, 0, 2, 1)},
                {"properties": {"id": "upper", "part_of": "whole"}, "geometry": box(0, 0, 1, 1)}]
    ways = [{"class": "river", "name": "A", "geometry": shapely.LineString([(0, 0.5), (3, 0.5)])}]
    fc = build.rivers(ways, outlines)
    got = {f["properties"]["catchment"]: shapely.geometry.shape(f["geometry"]).length for f in fc["features"]}
    assert got == pytest.approx({"upper": 1, "whole": 1, None: 1})
