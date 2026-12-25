import json
from pathlib import Path

import numpy as np
import pytest

from fiman.library import basins

affine = pytest.importorskip("affine")
ROOT = Path(__file__).parents[1]
TR = affine.Affine(0.1, 0, 38.0, 0, -0.1, -6.0)  # 10 x 10 cells: 38 to 39 E, 6 to 7 S


def test_only_complete_basins_that_reach_the_area_are_kept_and_kept_whole():
    label = np.zeros((10, 10), dtype="int32")
    label[1:9, 1:4] = 1   # reaches the area, and goes on far outside it
    label[3:10, 4:6] = 2  # reaches the area but runs into the edge of the terrain
    label[1:3, 7:9] = 3   # elsewhere
    label[4:6, 6:8] = 4   # in the area, but on the excluded island
    aoi = {"bbox": [38.2, -6.6, 38.7, -6.3], "exclude_boxes": [[38.65, -6.6, 38.9, -6.4]]}
    assert basins.whole(label, TR, aoi).tolist() == [1]


def test_coarser_terrain_keeps_the_mean_height_and_the_coast():
    dem = np.array([[1, 3, basins.NODATA, basins.NODATA], [5, 7, basins.NODATA, 9]], dtype="float32")
    z, tr = basins.coarser(dem, TR, 2)
    assert z.tolist() == [[4, basins.NODATA]]
    assert tr.a == pytest.approx(0.2) and (tr.c, tr.f) == (TR.c, TR.f)


def test_ridge_is_not_taken_for_a_coast():
    pytest.importorskip("pyflwdir")
    pytest.importorskip("rasterio")
    # a valley falling to the south, with a hollow right at its western ridge
    y, x = np.mgrid[0:60, 0:60]
    dem = (20 + (59 - y) * 0.5 + abs(x - 30) * 1.0).astype("float32")
    dem[-1] = basins.NODATA
    mask = np.zeros(dem.shape, dtype=bool)
    mask[5:58, 10:50] = True
    cfg = {"stream_min_area_km2": 0.5, "burn_streams_m": 0, "mapped_stream_min_area_km2": 0.5}
    tr = affine.Affine(1 / 3600, 0, 39.0, 0, -1 / 3600, -6.0)
    h = basins.heights(dem, tr, mask, [], cfg)
    assert h["land"].sum() == mask.sum()
    ridge, valley = h["hand"][50, 10], h["hand"][50, 30]
    assert ridge > 15 and valley == 0  # with the ridge as a coast, its cells would have no river (NaN)


def test_published_basins_are_whole_rivers_not_boxes():
    data = json.loads((ROOT / "web/prone/basins.geojson").read_text(encoding="utf-8"))
    size = {f["properties"]["id"]: f["properties"]["area_km2"] for f in data["features"]}
    assert 16_000 < size["ruvu"] < 19_000
    for f in data["features"]:  # a cut would show as a long straight side along a parallel or meridian
        ring = np.array(f["geometry"]["coordinates"][0])
        step = np.abs(np.diff(ring, axis=0))
        straight = np.where(step.min(axis=1) < 1e-4, step.max(axis=1), 0)
        assert straight.max() < 0.03


def test_cut_area_holds_every_outline_the_map_draws():
    shapely = pytest.importorskip("shapely")
    read = lambda name: [shapely.geometry.shape(f["geometry"]) for f in  # noqa: E731
                         json.loads((ROOT / "web" / "prone" / name).read_text(encoding="utf-8"))["features"]]
    area, = read("region.geojson")
    assert area.is_valid
    for outline in read("basins.geojson"):
        assert outline.buffer(0).difference(area).area < 1e-6  # square degrees: 0.01 km2, from rounding
    # satellite rain is asked for over all of it (SAT_BOX in web/live.js)
    west, south, east, north = area.bounds
    assert west > 37.2 and south > -7.9 and east < 39.6 and north < -6.2
