import datetime as dt
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("rasterio")
pytest.importorskip("pyproj")
from affine import Affine  # noqa: E402
from shapely.geometry import box  # noqa: E402

from fiman import config  # noqa: E402
from fiman.flood_mapping import wide  # noqa: E402

CRS = "EPSG:32737"
BOX = (38.0, -7.0, 38.5, -6.5)
GRID = Affine(400, 0, 389000, 0, -400, 9282000)  # coarse cells around BOX
SHAPE = (150, 150)


def picture(day: int, orbit: int, month: int = 12):
    return SimpleNamespace(datetime=dt.datetime(2026, month, day), properties={"sat:relative_orbit": orbit})


def test_tiles_cover_the_whole_area_once():
    area = box(37.3, -7.7, 39.5, -6.3)
    got = wide.tiles(area, 0.5)
    assert len(got) == len(set(got))
    assert sum(area.intersection(box(*t)).area for t in got) == pytest.approx(area.area)


def test_passes_are_newest_first_and_dry_days_are_thinned():
    got = wide.passes([picture(1, 6), picture(9, 57), picture(9, 57), picture(5, 6)])
    assert [(p[0].datetime.day, len(p)) for p in got] == [(9, 2), (5, 1), (1, 1)]
    assert len({i.datetime for i in wide.thinned([picture(d, 6) for d in range(1, 26)], 10)}) <= 10


def test_prone_ground_is_read_from_the_published_pictures():
    # Lower Ruvu floodplain and the Uluguru mountains.
    from pyproj import Transformer

    to = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform
    x, y = to(38.72, -6.70)
    assert wide.prone(Affine(100, 0, x - 5000, 0, -100, y + 5000), CRS, (100, 100)).mean() > 0.3
    x, y = to(37.68, -7.0)
    assert wide.prone(Affine(100, 0, x - 5000, 0, -100, y + 5000), CRS, (100, 100)).mean() < 0.3


def fake(monkeypatch, west_only_day: int):
    """The newest pass covers only the west half; the older one covers all and is wet everywhere."""
    half = np.zeros(SHAPE, dtype=bool)
    half[:, :75] = True

    def change(cat, pictures, base, bbox, res, cfg):
        newest = pictures[0].datetime.day == west_only_day
        valid = half if newest else np.ones(SHAPE, dtype=bool)
        water = np.zeros(SHAPE, dtype=bool) if newest else np.ones(SHAPE, dtype=bool)
        return water, valid, SimpleNamespace(affine=GRID, crs=CRS), {}

    def search(cat, collection, bbox, window):
        return [picture(1, 6, 7), picture(1, 57, 7)] if window == "dry" else [picture(3, 57), picture(9, 6)]

    monkeypatch.setattr(wide.pc, "catalog", lambda: None)
    monkeypatch.setattr(wide.pc, "search", search)
    monkeypatch.setattr(wide.pc, "change", change)
    monkeypatch.setattr(wide, "prone", lambda affine, crs, shape: np.ones(shape, dtype=bool))
    return half


def test_an_older_pass_only_fills_what_the_newest_did_not_see(monkeypatch):
    half = fake(monkeypatch, west_only_day=9)
    got = wide.tile(BOX, box(*BOX), "event", "dry", config.load_flood_config())
    wanted = wide.inside(box(*BOX), GRID, CRS, SHAPE)
    assert not (got["water"] & half).any()          # the newest pass says dry there
    assert (got["water"] == (wanted & ~half)).all()  # nothing outside the tile either
    assert got["seen"] == wanted.sum()
    assert len(got["times"]) == 2


def test_the_rest_of_the_basins_leaves_out_the_city_box_and_survives_a_bad_tile(monkeypatch):
    fake(monkeypatch, west_only_day=9)
    asked = []
    real = wide.tile

    def tile(t, *args):
        asked.append(t)
        if t[0] < 38.0:
            raise OSError("download failed")
        return real(t, *args)

    monkeypatch.setattr(wide, "tile", tile)
    monkeypatch.setattr(wide, "region", lambda: box(37.6, -6.95, 39.0, -6.55))
    aoi = {"bbox": [38.70, -7.30, 39.60, -6.35]}
    got = wide.run("event", "dry", aoi, config.load_flood_config())
    assert all(t[0] < 38.7 for t in asked)
    assert asked.count((37.5, -7.0, 38.0, -6.5)) == 2
    assert 0 < got["seen_area_km2"] < got["area_km2"]
    assert max(x for f in got["features"] for x, _ in f["geometry"]["coordinates"][0]) < 38.72


def test_the_city_box_and_the_rest_make_the_whole_region():
    aoi = config.load_aoi("dar_es_salaam")
    rest = wide.region().difference(box(*aoi["bbox"]))
    assert wide.area_km2(rest, CRS) > 10000
    assert rest.bounds[0] < 37.3
