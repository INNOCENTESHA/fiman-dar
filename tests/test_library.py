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
    pytest.importorskip("pysheds")
    from affine import Affine

    from fiman.library import hand

    # A V-shaped valley draining south (steep sides, gentle down-valley slope); channel at column 30.
    rows, cols = 80, 61
    r, c = np.mgrid[0:rows, 0:cols]
    dem = 10 + 1.0 * np.abs(c - 30) + 0.05 * (rows - r)
    res = 30
    affine = Affine(res, 0, 500000, 0, -res, 9250000)
    outlet = affine @ (30.5, rows - 1.5)
    out = hand.compute(dem.astype("float32"), affine, "EPSG:32737", outlet, res,
                       outlet_snap_min_area_km2=0.5, stream_min_area_km2=0.1)
    h = out["hand"]
    assert out["basin"].sum() > 0.5 * rows * cols
    assert np.allclose(h[40, 28:33], [2, 1, 0, 1, 2])   # HAND = height above the channel
    assert h[40, 5] > 10                           # high on the valley side
