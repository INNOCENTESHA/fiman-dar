import json
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("rasterio")
odc_geobox = pytest.importorskip("odc.geo.geobox")

from fiman import config  # noqa: E402
from fiman.flood_mapping import history, pc  # noqa: E402

N = 60


def test_season_runs_from_october_and_is_compared_with_the_dry_months_before():
    rainy, dry = history.windows(2023)
    assert (str(rainy.start), str(rainy.end)) == ("2023-10-01", "2024-06-01")
    assert (str(dry.start), str(dry.end)) == ("2023-06-01", "2023-10-01")


def fake_archive(monkeypatch, wet_days, dry_count=4):
    """Land at -8 dB; on `wet_days` a 10 x 10 cell patch drops to -20 dB."""
    import datetime as dt

    import xarray as xr

    grid = odc_geobox.GeoBox.from_bbox((530000, 9240000, 530000 + N * 20, 9240000 + N * 20),
                                       "EPSG:32737", resolution=20)

    def item(day):
        return SimpleNamespace(datetime=dt.datetime.fromisoformat(day), id=day,
                               properties={"sat:relative_orbit": 57})

    def search(cat, collection, bbox, window):
        if collection != "sentinel-1-rtc":
            return [collection]
        if window.start.month == 6:
            return [item(f"{window.start.year}-07-{d + 1:02d}") for d in range(dry_count)]
        return [item("2023-11-02"), item("2024-04-25"), item("2024-05-07")]

    def load(items, band, bbox, crs, res, like=None):
        if band == "data":
            v = np.full((1, N, N), 10.0)
        elif band == "occurrence":
            v = np.zeros((1, N, N))
        else:
            v = np.full((len(items), N, N), 10 ** -0.8, dtype="float32")
            for k, i in enumerate(items):
                if i.id in wet_days:
                    v[k, 20:30, 20:30] = 0.01
        ds = xr.Dataset({band: (("time", "y", "x"), v)}, coords=odc_xr.xr_coords(grid))
        return ds

    odc_xr = pytest.importorskip("odc.geo.xr")
    monkeypatch.setattr(pc, "catalog", lambda: None)
    monkeypatch.setattr(pc, "search", search)
    monkeypatch.setattr(pc, "_load", load)


def test_new_water_is_counted_per_picture(monkeypatch):
    fake_archive(monkeypatch, {"2024-04-25", "2024-05-07"})
    s = history.season_counts(2023, {"bbox": [0, 0, 1, 1], "hotspots": []}, config.load_flood_config())
    assert s["seen"].min() == s["seen"].max() == 3
    assert s["flooded"][25, 25] == 2 and s["flooded"][5, 5] == 0
    assert [p["km2"] > 0 for p in json.loads(s["pictures"])] == [False, True, True]


def test_an_orbit_without_dry_season_pictures_is_left_out(monkeypatch):
    fake_archive(monkeypatch, {"2024-04-25"}, dry_count=2)
    assert history.season_counts(2023, {"bbox": [0, 0, 1, 1]}, config.load_flood_config()) is None


def test_merge_grades_cells_by_the_number_of_wet_seasons(tmp_path):
    for y in range(2018, 2023):
        flooded = np.zeros((N, N), dtype="uint8")
        flooded[10:20, 10:20] = 1               # every season
        flooded[30:40, 30:40] = y < 2020        # two seasons
        flooded[45:55, 10:20] = 3 * (y == 2018)  # three times in one season
        np.savez(tmp_path / f"season-{y}.npz", season=y, flooded=flooded,
                 seen=np.full((N, N), 9, dtype="uint8"),
                 affine=np.array([20, 0, 530000, 0, -20, 9247000.0]), crs="EPSG:32737",
                 pictures=json.dumps([{"date": f"{y}-11-01", "km2": 0.1}]))
    s = history.merge(tmp_path, tmp_path / "out", config.load_flood_config())
    assert s["km2"] == {"1": 0.0, "2": 0.0, "3": 0.0} and s["seasons"] == [2018, 2019, 2020, 2021, 2022]
    got = json.loads((tmp_path / "out/history.geojson").read_text())["features"]
    assert sorted(f["properties"]["class"] for f in got) == [1, 2, 3]
    assert np.load(tmp_path / "out/history.npz")["flooded"][50, 15] == 3
