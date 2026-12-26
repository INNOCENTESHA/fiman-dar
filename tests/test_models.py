import numpy as np
import pytest

from fiman.models import lisflood as lf


def test_hyetograph_sums_and_peaks():
    r = lf.hyetograph(120, 24, 12, 3)
    assert len(r) == 24 and abs(sum(r) - 120) < 0.01
    assert max(r) == r[11] or max(r) == r[12]


def test_par_and_bci():
    par = lf.par_file("rain_50mm", 108000, 8.3e-7)
    assert "acceleration" in par and "rainfall rain_50mm.rain" in par and "sim_time 108000" in par
    assert lf.bci_file(0, 0, 10, 20).splitlines()[2] == "W 0 20 FREE"


def test_asc_roundtrip_and_classes(tmp_path):
    a = np.array([[0.0, 0.2], [0.6, np.nan]], dtype="float32")
    lf.write_asc(tmp_path / "a.asc", a, 0, 0, 30)
    b = lf.read_asc(tmp_path / "a.asc")
    assert b.shape == (2, 2) and np.isnan(b[1, 1]) and abs(b[1, 0] - 0.6) < 1e-6
    assert lf.classify(b, [0.15, 0.3, 0.5]).tolist() == [[0, 1], [3, 0]]


def test_manning_grid():
    wc = np.array([[50, 10], [99, 80]])
    n = lf.manning_grid(wc, {"default": 0.06, "classes": {50: 0.035, 10: 0.1, 80: 0.03}})
    assert n.tolist() == [[np.float32(0.035), np.float32(0.1)], [np.float32(0.06), np.float32(0.03)]]


def test_wflow_helpers():
    from fiman.models import wflow as wf

    assert wf.river_width(np.array([0.0, 100.0, 1e6])).tolist()[0] == 2.0
    pts = wf.weather_grid([37.2, -7.9, 39.6, -6.2], 0.5)
    assert len(pts) == 3 * 5 and all(-7.9 < la < -6.2 and 37.2 < lo < 39.6 for la, lo in pts)
    lat, lon = np.meshgrid([-6.3, -7.8], [37.3, 39.5], indexing="ij")
    idx = wf.nearest_index(pts, lat, lon)
    assert idx.shape == (2, 2) and pts[idx[0, 0]][0] > pts[idx[1, 0]][0]
    toml = wf.toml_text({}, "2022-01-01", "2026-12-27",
                        [{"id": "ruvu", "lat": -6.7, "lon": 38.7}])
    assert 'header = "ruvu"' in toml and "starttime = 2022-01-01T00:00:00" in toml
    import tomllib
    assert tomllib.loads(toml)["model"]["type"] == "sbm"


def test_slope_of_tilted_plane():
    Affine = pytest.importorskip("affine").Affine

    from fiman.models import wflow as wf

    t = Affine(0.01, 0, 39.0, 0, -0.01, -6.0)
    dem = np.tile(np.arange(10, dtype="float32") * 11.132, (5, 1))  # 11.1 m per 0.01 deg east
    s = wf.slope_mm(dem, t)
    assert abs(float(s[2, 5]) - 0.01 / np.cos(np.radians(-6.025))) < 2e-4


def test_clean_ldd_makes_outflow_pits_and_finds_loops():
    from fiman.models import wflow as wf

    ldd = np.array([[6, 6, 2], [6, 6, 6]], dtype="uint8")  # bottom row drains east, out of the mask
    keep = np.array([[True, True, True], [True, True, False]])
    out = wf.clean_ldd(ldd, keep)
    assert out[1, 2] == 255 and out[1, 1] == 5 and out[0, 2] == 5
    loop = np.array([[6, 4]], dtype="uint8")
    with pytest.raises(ValueError):
        wf.clean_ldd(loop, np.ones_like(loop, dtype=bool))


def test_snap_gauges_picks_biggest_nearby_river():
    from fiman.models import wflow as wf

    ys = np.array([-6.0, -6.01, -6.02, -6.03])
    xs = np.array([39.0, 39.01, 39.02, 39.03])
    river = np.zeros((4, 4), dtype="uint8")
    river[2, 2] = river[1, 1] = 1
    upa = np.zeros((4, 4))
    upa[2, 2], upa[1, 1] = 500.0, 20.0
    g = wf.snap_gauges(ys, xs, river, upa, [{"id": "a", "lat": -6.0, "lon": 39.0}])
    assert g[0]["model_lat"] == -6.02 and g[0]["model_lon"] == 39.02
    assert wf.snap_gauges(ys, xs, river * 0, upa, [{"id": "b", "lat": -6.0, "lon": 39.0}]) == []


def test_snap_gauges_respects_min_area():
    from fiman.models import wflow as wf

    ys = -6.0 - np.arange(12) * 0.01
    xs = 39.0 + np.arange(12) * 0.01
    river = np.zeros((12, 12), dtype="uint8")
    upa = np.zeros((12, 12))
    river[1, 1], upa[1, 1] = 1, 100.0      # tributary next to the gauge
    river[7, 7], upa[7, 7] = 1, 15000.0    # main river further away
    g = wf.snap_gauges(ys, xs, river, upa, [{"id": "r", "lat": -6.0, "lon": 39.0, "model_min_km2": 10000}])
    assert g[0]["model_uparea_km2"] == 15000.0


def test_merge_combines_scenarios(tmp_path):
    import json

    for mm in (120, 50):
        (tmp_path / f"rain_{mm}mm.json").write_text(json.dumps({"name": f"rain_{mm}mm", "rain_24h_mm": mm}))
    out = lf.merge(tmp_path)
    assert [s["rain_24h_mm"] for s in out["scenarios"]] == [50, 120]
    assert (tmp_path / "model.json").exists()


def test_rivers_are_opened_through_false_dams():
    pytest.importorskip("pyflwdir")
    from fiman.models import lisflood as lf

    y, x = np.mgrid[0:21, 0:40]
    dem = ((40 - x) / 10 + 5 + abs(y - 10) * 0.5).astype("float32")  # a valley that falls to the east
    dem[:, 20] += 4  # a bridge and its embankment
    dem[:, 0] = 9000  # the wall around a basin
    sea = np.zeros(dem.shape, dtype=bool)
    sea[:, -1] = True
    river = np.zeros(dem.shape, dtype=bool)
    river[10, 1:] = True
    out = lf.open_rivers(dem, sea, river)
    assert (np.diff(out[10, :-1]) <= 0).all()
    assert (out[~river] == dem[~river]).all()
    assert out[10, 20] == dem[10, 19]


def test_diagonal_rivers_are_open_through_the_sides_of_cells():
    pyflwdir = pytest.importorskip("pyflwdir")
    from fiman.models import lisflood as lf

    y, x = np.mgrid[0:30, 0:30]
    dem = (20 - (x + y) / 10 + abs(x - y) * 1.0).astype("float32")  # a valley that falls to the south-east
    dem[(x + y > 28) & (x + y < 32)] += 5  # an embankment across it
    dem[0, :] = dem[:, 0] = 9000
    sea = (x + y) > 54
    river = (x == y) & (x > 0)
    out = lf.open_rivers(dem, sea, river)
    ground = np.where(sea, -9999, out).astype("float32")
    pond = pyflwdir.dem.fill_depressions(ground, nodata=-9999.0, outlets="edge", connectivity=4)[0] - ground
    assert pond[river & ~sea].max() < 0.01


def test_river_cells_cover_every_flood_domain():
    pytest.importorskip("rasterio")
    from pyproj import Transformer
    from rasterio.transform import from_origin

    from fiman.models import forecast_flood as ff

    to = Transformer.from_crs("EPSG:4326", "EPSG:32737", always_xy=True).transform
    for d in ff.domains():
        w, s, e, n = d["box"]
        (x0, y0), (x1, y1) = to(w, s), to(e, n)
        shape = (int((y1 - y0) / 200), int((x1 - x0) / 200))
        assert ff.river_cells(shape, from_origin(x0, y1, 200, 200), "EPSG:32737").sum() > 20, d["id"]


def test_small_hollows_are_filled_and_large_ones_kept():
    pytest.importorskip("pyflwdir")
    from fiman.models import lisflood as lf

    dem = np.add.outer(np.zeros(40), np.arange(40, 0, -1) / 10 + 5).astype("float32")  # falls to the east
    sea = np.zeros(dem.shape, dtype=bool)
    sea[:, -1] = True
    dem[5, 5] -= 3
    dem[20:30, 10:20] -= 3
    out = lf.level_hollows(dem, sea, 9)
    assert out[5, 5] == pytest.approx(dem[5, 6], abs=0.11)
    changed = out != dem
    assert changed.sum() == 1
