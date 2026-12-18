import numpy as np
import pytest

box = pytest.importorskip("shapely.geometry").box

from fiman.smooth import smooth_polygon  # noqa: E402


def test_smoothing_rounds_a_staircase_and_keeps_its_area():
    steps = box(0, 0, 10, 1).union(box(0, 1, 8, 2)).union(box(0, 2, 6, 3)).union(box(0, 3, 4, 4))
    s = smooth_polygon(steps, cell=1.0)
    assert s.is_valid and not s.is_empty
    assert abs(s.area - steps.area) / steps.area < 0.12
    assert s.hausdorff_distance(steps) < 0.8
    # more vertices than the 8-corner staircase, i.e. rounded corners
    assert len(np.asarray(s.exterior.coords)) > 9


def test_smoothing_keeps_holes():
    ring = box(0, 0, 10, 10).difference(box(4, 4, 6, 6))
    s = smooth_polygon(ring, cell=1.0)
    assert len(list(s.interiors)) == 1
