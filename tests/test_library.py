import numpy as np
import pytest

from fiman.library import impacts


def test_counts_and_lengths_by_stage():
    first = np.array([0.2, 0.9, 1.4, np.nan, 6.0])
    assert impacts.count_by_stage(first, [0.5, 1.0, 2.0, 5.0]) == [1, 2, 3, 3]
    lengths = np.array([1000, 500, 250, 4000, 100])
    assert impacts.length_by_stage(first, lengths, [0.5, 2.0]) == [1.0, 1.75]


def test_road_first_flood_and_sampling():
    hand = np.array([[0.0, 1.0], [2.0, np.nan]], dtype="float32")
    vals = impacts.flood_stage_at(hand, np.array([0, 1, 1, 5]), np.array([1, 0, 1, 0]))
    assert vals[0] == 1.0 and vals[1] == 2.0 and np.isnan(vals[2]) and np.isnan(vals[3])
    roads = impacts.road_first_flood([np.array([3.0, 1.2]), np.array([np.nan])])
    assert roads[0] == pytest.approx(1.2) and np.isnan(roads[1])
    assert impacts.polyline_length_m(np.array([0, 3]), np.array([0, 4])) == 5.0


def test_hand_on_synthetic_valley():
    pytest.importorskip("pyflwdir")
    from affine import Affine

    from fiman.library import hand

    # A V-shaped valley draining south (steep sides, gentle down-valley slope); channel at column 30.
    rows, cols = 80, 61
    r, c = np.mgrid[0:rows, 0:cols]
    dem = 10 + 1.0 * np.abs(c - 30) + 0.05 * (rows - r)
    res = 30
    affine = Affine(res, 0, 500000, 0, -res, 9250000)
    outlet = affine @ (30.5, rows - 1.5)
    out = hand.compute(dem.astype("float32"), affine, outlet, res,
                       outlet_snap_min_area_km2=0.5, stream_min_area_km2=0.1)
    h = out["hand"]
    assert out["basin"].sum() > 0.5 * rows * cols
    assert np.allclose(h[40, 28:33], [2, 1, 0, 1, 2], atol=0.15)   # HAND = height above the channel
    assert h[40, 5] > 10                           # high on the valley side


def test_tiles_cover_bbox_and_round_coords():
    from fiman.library.__main__ import round_coords, tiles

    t = tiles((-7.3, 38.7, -6.35, 39.6), 2)
    assert len(t) == 4 and t[0].startswith("-7.30000,38.70000") and t[-1].endswith("-6.35000,39.60000")
    assert round_coords({"c": [[39.123456789, -6.1]]}) == {"c": [[39.12346, -6.1]]}


def test_region_mode_has_no_outlet():
    pytest.importorskip("pyflwdir")
    import numpy as np
    from affine import Affine

    from fiman.library import hand

    dem = np.add.outer(np.zeros(20), np.abs(np.arange(20) - 10)).astype("float32") + 5
    dem[:, 10] = np.linspace(5, 4, 20)
    out = hand.compute(dem, Affine(30, 0, 500000, 0, -30, 9200000), None, 30,
                       outlet_snap_min_area_km2=0.5, stream_min_area_km2=0.005)
    assert out["basin"].all() and np.nanmax(out["hand"]) > 0


def test_burned_streams_steer_the_flow_but_keep_real_heights():
    pytest.importorskip("pyflwdir")
    pytest.importorskip("rasterio")
    from affine import Affine
    from shapely.geometry import LineString

    from fiman.library import hand, streams

    # A plain falling south to the sea, lowest along column 10; the mapped river runs down column 30.
    rows, cols, res = 80, 41, 30
    r, c = np.mgrid[0:rows, 0:cols]
    dem = (4 + 0.05 * (rows - r) + 0.05 * abs(c - 10)).astype("float32")
    dem[40, 30] += 3                      # a bridge deck across the river
    dem[-3:] = 0                          # sea
    aff = Affine(res, 0, 500000, 0, -res, 9200000)
    line = LineString([aff @ (30.5, 5.5), aff @ (30.5, rows - 1.5)])   # starts inland, like a real river
    mask = streams.cells([line], dem.shape, aff)
    assert mask[6:-2, 30].all() and mask.sum() == mask[:, 30].sum()
    low = streams.burn(dem, mask, 10)
    assert np.isclose(low[9, 30], dem[9, 30] - 10) and low[9, 10] == dem[9, 10]

    out = hand.compute(dem, aff, None, res, 0.5, 0.2, mask, 10, 0.05)
    h = out["hand"]
    assert out["streams"][30:76, 30].all()          # the river follows the map, bridge included
    assert np.allclose(h[60:70, 30], 0)
    assert 0 < h[60, 32] < 0.5                      # real height above the bank, not the burned 10 m
    assert np.isnan(h[-1]).all()                    # the sea is not land


def test_waterways_keeps_only_lines():
    shapely = pytest.importorskip("shapely")
    from fiman.library import overture

    class Con:
        def sql(self, q):
            self.q = q
            return self

        def fetchall(self):
            line, pond = shapely.LineString([(39, -6.8), (39.1, -6.8)]), shapely.Point(39, -6.8).buffer(0.01)
            return [("river", "Msimbazi River", shapely.to_wkb(line)), ("stream", None, shapely.to_wkb(pond))]

    con = Con()
    got = overture.waterways([38.7, -7.3, 39.6, -6.3], "2026-01-01.0", con)
    assert [(g["class"], g["name"]) for g in got] == [("river", "Msimbazi River")]
    assert "bbox.xmin <= 39.6" in con.q and "bbox.xmax >= 38.7" in con.q


def test_picture_holds_the_first_stage_that_floods_a_cell():
    from fiman.library.__main__ import STEP, first_stage

    stages = [0.5, 1.0, 2.0]
    hand = np.array([0.0, 0.5, 0.6, 2.0, 2.1, np.nan])
    assert first_stage(hand, stages).tolist() == [1, 1, 2, 3, 0, 0]
    assert STEP * 8 < 256  # the eight stages of config/library.yaml fit in one byte


def test_points_find_their_height_in_the_right_set_of_basins():
    affine = pytest.importorskip("affine")
    from fiman.library.__main__ import cell_km2, height_at

    fine = {"hand": np.array([[1.0, np.nan]]), "transform": affine.Affine(0.1, 0, 39.0, 0, -0.1, -6.0)}
    coarse = {"hand": np.array([[4.0]]), "transform": affine.Affine(0.5, 0, 38.5, 0, -0.5, -6.0)}
    got = height_at([fine, coarse], [39.05, 39.15, 38.7, 40.0], [-6.05, -6.05, -6.2, -6.0])
    assert got[[0, 2]].tolist() == [1.0, 4.0] and np.isnan(got[[1, 3]]).all()
    assert cell_km2(fine)[0, 0] == pytest.approx(122.4, abs=0.5)
